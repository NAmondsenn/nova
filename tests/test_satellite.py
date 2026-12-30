"""
Satellite Test
Checks the Pi's own program - hearing the wake word, sending what's said, and playing
and stopping what the brain sends - against a fake brain over a socketpair, with
fakes in place of the microphone, speaker and wake word, so nothing is opened or
loaded. Needs numpy installed (as it is on the Pi), and is skipped anywhere it isn't.
"""

import datetime
import json
import logging
import os
import queue
import socket
import subprocess
import threading
import time
import types
import wave
from functools import partial

import pytest

np = pytest.importorskip("numpy")

import satellite
from voice_assistant import fallback, paths, pc_volume, pc_windows, protocol, satellite_link, storage, wake_clips
from voice_assistant.fallback import AlarmCopy, Phrase, StateCopy
from voice_assistant.notes import NoteRefused
from voice_assistant.press import PressListener
from voice_assistant.screen_orb import LINGER
from voice_assistant.shortcut import Shortcut
from voice_assistant.tray import MAC_ICON_FILES
from voice_assistant.update_install import InstallRefused
from voice_assistant.update_receive import NOT_FROM_THE_BRAIN, WRONG_FORMAT
from voice_assistant.update_state import UpdateState
from voice_assistant.wake_clips import WakeClips
from voice_assistant.windows_media import UNCHANGED

PASSWORD = "the-bedroom-satellites-password"
RATE = 16000
# The fake microphone hears this many times faster than real time, so a 10 second
# recording takes one.
SPEED = 10
PHRASE = "/sounds/cant_reach_server.wav"


def samples(start, end):
    """What the fake microphone hears between two positions: each sample is its own position."""
    return (np.arange(start, end) % 32768).astype(np.int16)


def wait_for(condition, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.005)
    return False


def connected(made):
    """
    Whether the satellite has the brain - not just whether the brain has its hello,
    which comes first. A wake word said in between is sent nowhere, and gets the phrase.
    """
    return made.link is not None and made.link.connected


class FakeBrain:
    """Admits the satellite over a socketpair, and keeps everything it sends but pings."""

    def __init__(self):
        self.up = True
        self.admitting = 0
        self.said_hello = []
        self.received = []
        self.sockets = []
        self.stream = None
        self.lock = threading.Lock()

    @property
    def hellos(self):
        """
        The hello of each satellite it let in. The satellite can have the brain a moment before
        this has kept what it said, so it waits for whoever is still being let in.
        """
        wait_for(lambda: not self.admitting)
        return self.said_hello

    def connect(self, address, timeout=None):
        """Stands in for socket.create_connection."""
        if not self.up:
            raise ConnectionRefusedError("The brain is down")
        ours, theirs = socket.socketpair()
        theirs.settimeout(timeout)
        self.sockets.append(ours)
        with self.lock:
            self.admitting += 1
        threading.Thread(target=self._serve, args=(ours,), daemon=True).start()
        return theirs

    def _serve(self, sock):
        stream = sock.makefile("rwb")
        try:
            try:
                hello = protocol.admit(stream, lambda name: PASSWORD)
                self.stream = stream
                self.said_hello.append(hello)
            finally:
                with self.lock:
                    self.admitting -= 1
            while True:
                message, payload = protocol.receive(stream)
                if message["type"] == "ping":
                    self.say("pong")
                else:
                    self.received.append((message, payload))
        except (OSError, protocol.ProtocolError, protocol.Refused):
            pass

    def say(self, message_type, payload=b"", **fields):
        # The satellite can have the brain a moment before this has kept the stream it was let in on.
        assert wait_for(lambda: self.stream is not None)
        with self.lock:
            protocol.send(self.stream, message_type, payload, **fields)

    def drop(self):
        """Goes down part way through, and stays down."""
        self.up = False
        self.sockets[-1].shutdown(socket.SHUT_RDWR)

    def kinds(self):
        return [message["type"] for message, _ in self.received]

    def messages(self, kind):
        return [message for message, _ in self.received if message["type"] == kind]

    def recordings(self):
        return [np.frombuffer(payload, np.int16) for message, payload in self.received if message["type"] == "audio"]

    def close(self):
        for sock in self.sockets:
            sock.close()


class FakeReader:
    def __init__(self, microphone, position):
        self.microphone = microphone
        self.position = position

    def read(self, count, until=None):
        # The PC's microphone is only open while it's held - see Microphone.hold.
        if not self.microphone.always_open and not self.microphone.holds:
            self.microphone.unheld_reads += 1
        while self.microphone.position < self.position + count:
            # As the real one: given up when told to, with its place left where it was.
            if until is not None and until():
                return None
            time.sleep(0.001)
        heard = samples(self.position, self.position + count)
        self.position += count
        return heard


class FakeMicrophone:
    """
    Has been listening for a second when it starts, and hears SPEED times faster than real time
    - until a test has it die, as one unplugged does, from when it gives nothing at all.
    """

    def __init__(self, sample_rate=48000, echo=None, always_open=True):
        self.started = time.monotonic()
        self.closed = False
        self.always_open = always_open
        self.holds = 0
        self.unheld_reads = 0
        # When it died, by time.monotonic - None while it works.
        self.died = None

    def hold(self):
        self.holds += 1

    def release(self):
        assert self.holds > 0
        self.holds -= 1

    def die(self):
        """Gives nothing from now on: unplugged, or never there."""
        self.died = time.monotonic()

    def revive(self):
        """Gives audio again, from where it left off."""
        self.started += time.monotonic() - self.died
        self.died = None

    @property
    def silent_for(self):
        return 0.0 if self.died is None else time.monotonic() - self.died

    @property
    def position(self):
        now = time.monotonic() if self.died is None else self.died
        return RATE + int((now - self.started) * RATE * SPEED)

    def listen(self, start=None):
        return FakeReader(self, self.position if start is None else start)

    def close(self):
        self.closed = True


class FakeWake:
    """Hears the wake word whenever the test says it - as long as it's listening for it then."""

    # What it's listening for, and whether that's openWakeWord's stand-in, as the real one has them.
    wake_word_phrase = "Hey Nova"
    stand_in = False

    def __init__(self, config=None, microphone=None, playing=None):
        self.microphone = microphone
        # What the satellite says whether it's making a sound of its own with.
        self.playing = playing
        self.muted = False
        self.sensitivity = 0.5
        self.usual_sensitivity = None
        # A trained check, as the user's Pi has - None for none.
        self.voice_check = "a trained check"
        self.voice_check_threshold = 0.2
        self.heard_at = None
        self.listening = False
        self._said = queue.Queue()

    def set_muted(self, muted):
        self.muted = muted

    def say(self):
        """The user says the wake word. Returns the microphone position it's said at."""
        position = self.microphone.position
        self._said.put(position)
        return position

    def listen_once(self, until=None):
        # As the real one, only what's said from now on can wake it.
        now = self.microphone.position
        self.listening = True
        try:
            while True:
                if until is not None and until():
                    return None
                try:
                    position = self._said.get(timeout=0.005)
                except queue.Empty:
                    continue
                if position >= now and not self.muted:
                    self.heard_at = position
                    return 0.9
        finally:
            self.listening = False


class FakePlayback:
    """Plays until stopped, or until the test - or the end of its stream - finishes it."""

    def __init__(self, kind, volume, paused=False, **details):
        self.kind = kind
        self.volume = volume
        self.paused = paused
        self.stopped = False
        self.position = 0
        self.pieces = []
        self.filename = None
        # The fades it was asked for, as (volume, seconds).
        self.fades = []
        self.__dict__.update(details)
        self._finished = threading.Event()

    def fade_to(self, volume, seconds):
        self.fades.append((volume, seconds))

    @property
    def done(self):
        return self._finished.is_set()

    def wait(self, timeout=None):
        return self._finished.wait(timeout)

    def stop(self):
        self.stopped = True
        self._finished.set()

    def finish(self):
        self._finished.set()


class FakeSpeaker:
    def __init__(self, sample_rate=48000, echo_reference=None, always_open=True):
        self.sample_rate = sample_rate
        self.always_open = always_open
        self.playing = []
        self.silenced = set()
        self.closed = False
        # How many are holding the PC's speaker open - see Speaker.hold.
        self.holds = 0

    def hold(self):
        self.holds += 1

    def release(self):
        assert self.holds > 0
        self.holds -= 1

    def _start(self, playback):
        if playback.kind in self.silenced:
            playback.finish()
        self.playing.append(playback)
        return playback

    def play_file(self, filename, volume=1.0, kind="reply", cache=True, start=0.0, length=None):
        return self._start(FakePlayback(kind, volume, filename=filename, start=start, length=length))

    def play_stream(self, pieces, sample_rate=None, volume=1.0, kind="reply", paused=False, most_ahead=None):
        playback = self._start(FakePlayback(kind, volume, paused, sample_rate=sample_rate))

        def feed():
            for piece in pieces:
                if playback.done:
                    break
                playback.pieces.append(piece)
                playback.position += len(piece)
            pieces.close()
            # Played out as soon as the last of it has arrived.
            playback.finish()

        threading.Thread(target=feed, daemon=True).start()
        return playback

    def sounded_within(self, seconds):
        # Only what's playing now - the real one also counts what stopped up to so many
        # seconds ago, which needs a real output stream.
        self.lingers = seconds
        return any(not playback.done and not playback.paused for playback in self.playing)

    def files(self):
        return [playback.filename for playback in self.playing if playback.filename]

    def streams(self):
        return [playback for playback in self.playing if not playback.filename]

    def stop(self, kinds=None):
        for playback in list(self.playing):
            if (kinds is None or playback.kind in kinds) and not playback.done:
                playback.stop()

    def silence(self, kind):
        self.silenced.add(kind)
        self.stop([kind])

    def allow(self, kind):
        self.silenced.discard(kind)

    def close(self):
        self.stop()
        self.closed = True


class FakePress:
    """Stands in for the press listener, which would take a real port of this machine."""

    def __init__(self, port, on_press, on_open=None, on_quit=None, on_removal=None):
        self.port = port
        self.on_press = on_press
        self.on_open = on_open
        self.on_quit = on_quit
        self.on_removal = on_removal
        self.quit_key = "k" * 64 if on_quit is not None else None
        self.started = False
        self.closed = False

    def start(self):
        self.started = True

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(satellite_link, "SOCKET_TIMEOUT", 0.05)
    monkeypatch.setattr(satellite_link, "RETRY_FIRST", 0.02)
    monkeypatch.setattr(satellite_link, "RETRY_LONGEST", 0.05)
    # Next to nothing, so a test of a sleep isn't kept waiting: the tests of the wait set their own.
    monkeypatch.setattr(satellite_link, "WAKE_SETTLE", 0.01)
    monkeypatch.setattr(satellite, "FALLBACK_CHECK", 0.02)
    monkeypatch.setattr(satellite, "PROGRESS_EVERY", 0.02)


@pytest.fixture
def brain(monkeypatch):
    brain = FakeBrain()
    monkeypatch.setattr(satellite_link.socket, "create_connection", brain.connect)
    yield brain
    brain.close()


@pytest.fixture
def make(tmp_path, monkeypatch, make_config):
    monkeypatch.setenv("NOVA_BACKEND_TOKEN", PASSWORD)
    # Feishin's remote only where a test sets it up, whatever the machine running these has.
    for name in ("FEISHIN_REMOTE_USER", "FEISHIN_REMOTE_PASSWORD", "FEISHIN_REMOTE_PORT"):
        monkeypatch.delenv(name, raising=False)
    # Never the real data folder: running the satellite leaves a mark there.
    monkeypatch.setattr(satellite, "RUNNING_MARK", str(tmp_path / "running"))
    monkeypatch.setattr(satellite, "MIC_MUTE_FILE", str(tmp_path / "mic_muted_until.json"))
    monkeypatch.setattr(satellite, "UPDATE_FOLDER", str(tmp_path / "update"))
    # Not this checkout's own commit, which would change with every commit and say it
    # updates as a bundle: a satellite which can't update, unless a test says otherwise.
    monkeypatch.setattr(satellite.code_version, "running_version", lambda: None)
    monkeypatch.setattr(satellite.code_version, "update_format", lambda: None)
    monkeypatch.setattr(satellite, "Microphone", FakeMicrophone)
    monkeypatch.setattr(satellite, "Speaker", FakeSpeaker)
    monkeypatch.setattr(satellite, "WakeWordDetector", FakeWake)
    monkeypatch.setattr(satellite, "PressListener", FakePress)
    monkeypatch.setattr(satellite, "make_echo_canceller", lambda config, rate, engaged=True: None)
    # A Pi, as most of these tests are of one, and never the real machine's Downloads folder.
    monkeypatch.setattr(satellite, "machine_kind", lambda: "pi")
    monkeypatch.setattr(satellite, "downloads_folder", lambda: None)
    monkeypatch.setattr(satellite, "AlarmCopy", partial(AlarmCopy, str(tmp_path / "alarm_copy.json")))
    monkeypatch.setattr(satellite, "StateCopy", partial(StateCopy, str(tmp_path / "state.json")))
    monkeypatch.setattr(satellite, "Phrase", partial(Phrase, str(tmp_path / "phrase.wav"), PHRASE))
    monkeypatch.setattr(satellite, "WakeClips", partial(WakeClips, folder=str(tmp_path / "clips")))
    running = []

    def begin(made):
        def run():
            try:
                made.run()
            except SystemExit as e:
                made.exited.append(e.code)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        running.append((made, thread))

    def make(name="bedroom", start=True, tray=None, **sections):
        config = make_config(audio={"sample_rate": 48000, "pre_roll": 0.3},
                             backend={"address": "nova:10400", "satellite": name}, **sections)
        made = satellite.Satellite(config, tray=tray)
        made.latency_file = str(tmp_path / "latency.jsonl")
        # Filled with the exit code once run() ends.
        made.exited = []
        if start:
            begin(made)
        return made

    make.begin = begin
    yield make
    for made, thread in running:
        made.stop()
        thread.join(timeout=5)
    # One which didn't stop would ring, connect and log on into the tests after it.
    assert not [made for made, thread in running if thread.is_alive()], "A satellite didn't stop"


def entry(due):
    return {"id": "alarm-1@1729587600", "due": due, "kind": "alarm", "sound": "alarm_sound.wav"}


def test_the_wake_word_sends_the_pre_roll_then_the_recording(brain, make, tmp_path):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    heard_at = made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 3)
    brain.say("stop_listening")

    # Saying how much of the recording is from before the wake word - see audio.pre_roll.
    assert brain.messages("wake") == [{"type": "wake", "talked_over": False, "pre_roll": 4800, "recording": "wake-1"}]
    assert brain.kinds().index("wake") < brain.kinds().index("audio")
    pre_roll, first, second = brain.recordings()[:3]
    assert np.array_equal(pre_roll, samples(heard_at - 4800, heard_at))
    assert np.array_equal(first, samples(heard_at, heard_at + 1600))
    assert np.array_equal(second, samples(heard_at + 1600, heard_at + 3200))

    # Timed from the wake word to the reply's first sound.
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=1.0, kind="reply", paused=False)
    brain.say("stream_audio", np.array([1, 2, 3], np.int16).tobytes(), id="reply-1")
    latency = tmp_path / "latency.jsonl"
    assert wait_for(lambda: saved_whole(latency))
    (line,) = [json.loads(text) for text in latency.read_text().splitlines()]
    assert set(line["marks_ms"]) == {"wake", "reply_audio"}
    assert line["marks_ms"]["wake"] <= line["marks_ms"]["reply_audio"]


def latency_lines(tmp_path):
    return [json.loads(text) for text in (tmp_path / "latency.jsonl").read_text().splitlines()]


def saved_whole(path):
    """
    Whether a wake's timing is in its file whole - which is there a moment before its line is,
    so a test which read it as soon as it was there could find it empty.
    """
    return path.exists() and path.read_text().endswith("\n")


def test_a_reply_is_timed_from_when_it_starts_to_play(brain, make, tmp_path):
    # Not from when its first audio arrives, which can be a while before the speaker
    # plays it.
    made = make()
    let_play = threading.Event()
    play_stream = made.speaker.play_stream

    def play_stream_once_let(pieces, **details):
        def held():
            let_play.wait(5)
            yield from pieces
        return play_stream(held(), **details)

    made.speaker.play_stream = play_stream_once_let
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=1.0, kind="reply", paused=False)
    brain.say("stream_audio", np.array([1, 2, 3], np.int16).tobytes(), id="reply-1")
    try:
        # Arrived, and waiting for the speaker.
        assert wait_for(lambda: "reply-1" in made._playing and made._playing["reply-1"].pieces.qsize())
        assert not (tmp_path / "latency.jsonl").exists()
    finally:
        let_play.set()

    assert wait_for(lambda: saved_whole(tmp_path / "latency.jsonl"))
    (line,) = latency_lines(tmp_path)
    assert set(line["marks_ms"]) == {"wake", "reply_audio"}


class _HeardAsTheNextWakeComes:
    """A reply which starts to play as the wake word is said again, while its start is looked for."""

    def __init__(self, made):
        self.made = made
        self.position = 0

    def wait(self, timeout=None):
        with self.made._lock:
            self.made._start_timeline()
        self.position = 1024
        return False


def test_a_reply_starting_as_the_next_wake_comes_doesnt_time_that_wake(make, tmp_path):
    # It marked whatever wake was being timed once it started, so the next wake was given
    # the last one's reply - in latency.jsonl, as an answer far quicker than any.
    made = make(start=False)
    with made._lock:
        made._start_timeline()
    made._time_reply(_HeardAsTheNextWakeComes(made))

    # The last wake's timing was saved as the next began, without the reply.
    (line,) = latency_lines(tmp_path)
    assert set(line["marks_ms"]) == {"wake"}
    with made._lock:
        assert made._timeline is not None and set(made._timeline.marks) == {"wake"}


def test_a_wake_with_no_reply_is_timed_as_its_turn_ends(brain, make, tmp_path):
    # Rather than only at the next wake, which may be hours later.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")
    brain.say("allow", kind="announcement")

    assert wait_for(lambda: saved_whole(tmp_path / "latency.jsonl"), seconds=2)
    (line,) = latency_lines(tmp_path)
    assert set(line["marks_ms"]) == {"wake"}


def test_the_end_of_the_turn_before_leaves_a_wake_still_being_heard_untimed(brain, make, tmp_path):
    # The brain ended its last turn just as the wake word was heard, so that turn's end
    # arrives while this wake is being heard - and this wake's reply is still to come.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("allow", kind="announcement")
    assert wait_for(lambda: "announcement" not in made.speaker.silenced)
    brain.say("stop_listening")
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=1.0, kind="reply", paused=False)
    brain.say("stream_audio", np.array([1, 2, 3], np.int16).tobytes(), id="reply-1")

    assert wait_for(lambda: saved_whole(tmp_path / "latency.jsonl"))
    (line,) = latency_lines(tmp_path)
    assert set(line["marks_ms"]) == {"wake", "reply_audio"}


def test_the_recording_stops_when_the_brain_says(brain, make):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 3)
    brain.say("stop_listening")

    assert wait_for(lambda: made.wake.listening)
    sent = len(brain.recordings())
    time.sleep(0.1)
    assert len(brain.recordings()) == sent
    assert sum(len(piece) for piece in brain.recordings()) < 10 * RATE
    assert brain.messages("audio_end") == []


def test_the_satellite_records_for_as_long_as_the_brain_says(brain, make):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("state", volumes={}, muted=False, longest_request=15)
    assert wait_for(lambda: made.longest_request == 15)
    made.wake.say()
    assert wait_for(lambda: brain.messages("audio_end"), seconds=10)

    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "limit"}]
    assert sum(len(piece) for piece in brain.recordings()) == 15 * RATE
    # Each message still carries no more than the protocol allows.
    assert all(len(payload) <= protocol.MAX_AUDIO for message, payload in brain.received)


def test_the_satellites_own_most_is_thirty_seconds(brain, make):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("state", volumes={}, muted=False, longest_request=90)
    assert wait_for(lambda: made.longest_request == 30)
    made.wake.say()
    assert wait_for(lambda: brain.messages("audio_end"), seconds=15)

    assert sum(len(piece) for piece in brain.recordings()) == 30 * RATE


@pytest.mark.parametrize("sent", [{}, {"longest_request": "15"}, {"longest_request": True},
                                  {"longest_request": float("nan")}, {"longest_request": float("inf")},
                                  {"longest_request": 0}, {"longest_request": 1e-9}, {"longest_request": 0.5},
                                  {"longest_request": -5}, {"longest_request": None}],
                         ids=["none", "text", "bool", "nan", "inf", "zero", "tiny", "half", "negative", "null"])
def test_an_old_brain_leaves_the_satellite_at_ten_seconds(brain, make, sent):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("state", volumes={"general": 0.5}, muted=True, **sent)
    assert wait_for(lambda: made.wake.muted is True)

    assert made.longest_request == 10
    # And a good one afterwards still counts, so the bad one didn't wedge the state.
    brain.say("state", volumes={}, muted=False, longest_request=12)
    assert wait_for(lambda: made.longest_request == 12)
    brain.say("state", volumes={}, muted=False, **sent)
    assert wait_for(lambda: made.wake.muted is False)
    assert made.longest_request == 12


def test_a_longest_request_which_makes_no_sense_is_logged_once(brain, make, caplog):
    # The brain repeats its state at every change of volume, and the log shouldn't fill
    # with the same value.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    with caplog.at_level("WARNING", logger="satellite"):
        brain.say("state", volumes={}, muted=False, longest_request="15")
        brain.say("state", volumes={}, muted=True, longest_request="15")
        assert wait_for(lambda: made.wake.muted is True)
        # An old brain, which doesn't send it, is nothing to say.
        brain.say("state", volumes={}, muted=False)
        assert wait_for(lambda: made.wake.muted is False)
        brain.say("state", volumes={}, muted=True, longest_request=float("nan"))
        assert wait_for(lambda: made.wake.muted is True)
        brain.say("state", volumes={}, muted=False, longest_request=float("nan"))
        assert wait_for(lambda: made.wake.muted is False)

    said = [record.getMessage() for record in caplog.records if "longest_request" in record.getMessage()]
    assert len(said) == 2
    assert "'15'" in said[0] and "nan" in said[1]
    assert made.longest_request == 10


def test_the_satellite_listens_as_surely_as_the_brain_says(brain, make, caplog):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    assert made.wake.sensitivity == 0.5
    with caplog.at_level("INFO", logger="satellite"):
        brain.say("state", volumes={}, muted=False, wake_confidence=0.75)
        assert wait_for(lambda: made.wake.sensitivity == 0.75)
        # The brain repeats its state often, and the log shouldn't fill with the same value.
        brain.say("state", volumes={}, muted=False, wake_confidence=0.75)
        brain.say("state", volumes={}, muted=True, wake_confidence=0.75)
        assert wait_for(lambda: made.wake.muted is True)
    assert len([record for record in caplog.records
                if "Listening for the wake word at 0.75 now" in record.getMessage()]) == 1

    # A state without it changes nothing: an old brain.
    brain.say("state", volumes={}, muted=False)
    assert wait_for(lambda: made.wake.muted is False)
    assert made.wake.sensitivity == 0.75


def test_the_satellite_keeps_the_usual_bar_the_brain_sends_beside_the_one_in_force(brain, make):
    # For the log's line of a wake dropped under the raised one - see wake_word.py.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    assert made.wake.usual_sensitivity is None
    brain.say("state", volumes={}, muted=False, wake_confidence=0.75, usual_wake_confidence=0.5)
    assert wait_for(lambda: made.wake.usual_sensitivity == 0.5)
    assert made.wake.sensitivity == 0.75

    # An older brain sends none, and then there's no telling what was dropped: nothing is logged.
    brain.say("state", volumes={}, muted=True, wake_confidence=0.75)
    assert wait_for(lambda: made.wake.muted is True)
    assert made.wake.usual_sensitivity is None


@pytest.mark.parametrize("sent", ["0.5", True, float("nan"), float("inf"), 0, 1.5, 0.04, 1],
                         ids=["text", "bool", "nan", "inf", "zero", "over-one", "below-0.05", "one"])
def test_a_usual_bar_which_makes_no_sense_is_none_at_all(brain, make, sent):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("state", volumes={}, muted=False, wake_confidence=0.75, usual_wake_confidence=0.5)
    assert wait_for(lambda: made.wake.usual_sensitivity == 0.5)
    brain.say("state", volumes={}, muted=True, wake_confidence=0.75, usual_wake_confidence=sent)
    assert wait_for(lambda: made.wake.muted is True)
    assert made.wake.usual_sensitivity is None and made.wake.sensitivity == 0.75


@pytest.mark.parametrize("edge", [0.05, 0.99])
def test_a_wake_confidence_at_either_end_of_the_range_is_taken(brain, make, edge):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("state", volumes={}, muted=False, wake_confidence=edge)
    assert wait_for(lambda: made.wake.sensitivity == edge)


@pytest.mark.parametrize("sent", [{"wake_confidence": "0.75"}, {"wake_confidence": True},
                                  {"wake_confidence": float("nan")}, {"wake_confidence": float("inf")},
                                  {"wake_confidence": 0}, {"wake_confidence": -0.1}, {"wake_confidence": 1.5},
                                  {"wake_confidence": None}, {"wake_confidence": 0.04}, {"wake_confidence": 1}],
                         ids=["text", "bool", "nan", "inf", "zero", "negative", "over-one", "null", "below-0.05",
                              "one"])
def test_a_wake_confidence_which_makes_no_sense_is_ignored(brain, make, sent):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("state", volumes={}, muted=False, wake_confidence=0.75)
    assert wait_for(lambda: made.wake.sensitivity == 0.75)
    brain.say("state", volumes={}, muted=True, **sent)
    assert wait_for(lambda: made.wake.muted is True)

    assert made.wake.sensitivity == 0.75
    # And a good one afterwards still counts, so the bad one didn't wedge the state.
    brain.say("state", volumes={}, muted=False, wake_confidence=0.6)
    assert wait_for(lambda: made.wake.sensitivity == 0.6)


def test_the_satellite_checks_the_voice_as_surely_as_the_brain_says(brain, make, caplog):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    assert made.wake.voice_check_threshold == 0.2
    with caplog.at_level("INFO", logger="satellite"):
        brain.say("state", volumes={}, muted=False, voice_check=0.35)
        assert wait_for(lambda: made.wake.voice_check_threshold == 0.35)
        # The brain repeats its state often, and the log shouldn't fill with the same value.
        brain.say("state", volumes={}, muted=False, voice_check=0.35)
        brain.say("state", volumes={}, muted=True, voice_check=0.35)
        assert wait_for(lambda: made.wake.muted is True)
    assert len([record for record in caplog.records
                if "Checking it's your voice at 0.35 now" in record.getMessage()]) == 1

    # A state without it changes nothing: an old brain.
    brain.say("state", volumes={}, muted=False)
    assert wait_for(lambda: made.wake.muted is False)
    assert made.wake.voice_check_threshold == 0.35


@pytest.mark.parametrize("edge", [0, 0.0, 0.99, 0.5], ids=["int-zero", "zero", "top", "half"])
def test_a_voice_check_from_0_to_0_99_is_taken(brain, make, edge):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("state", volumes={}, muted=False, voice_check=edge)
    assert wait_for(lambda: made.wake.voice_check_threshold == edge)


def test_a_voice_check_of_0_says_its_off(brain, make, caplog):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    with caplog.at_level("INFO", logger="satellite"):
        brain.say("state", volumes={}, muted=False, voice_check=0)
        assert wait_for(lambda: made.wake.voice_check_threshold == 0)
    assert any("Not checking it's your voice now" in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize("sent", [{"voice_check": "0.3"}, {"voice_check": True}, {"voice_check": False},
                                  {"voice_check": float("nan")}, {"voice_check": float("inf")},
                                  {"voice_check": -0.1}, {"voice_check": 1}, {"voice_check": 1.5},
                                  {"voice_check": None}],
                         ids=["text", "true", "false", "nan", "inf", "negative", "one", "over-one", "null"])
def test_a_voice_check_which_makes_no_sense_is_ignored(brain, make, sent):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("state", volumes={}, muted=False, voice_check=0.4)
    assert wait_for(lambda: made.wake.voice_check_threshold == 0.4)
    brain.say("state", volumes={}, muted=True, **sent)
    assert wait_for(lambda: made.wake.muted is True)

    assert made.wake.voice_check_threshold == 0.4
    # And a good one afterwards still counts, so the bad one didn't wedge the state.
    brain.say("state", volumes={}, muted=False, voice_check=0.3)
    assert wait_for(lambda: made.wake.voice_check_threshold == 0.3)


def test_before_a_check_is_trained_its_setting_says_so(brain, make, caplog):
    # Not that a check is in force, which would mislead the first look at the log.
    made = make()
    made.wake.voice_check = None
    assert wait_for(lambda: connected(made) and made.wake.listening)
    with caplog.at_level("INFO", logger="satellite"):
        brain.say("state", volumes={}, muted=False, voice_check=0.35)
        assert wait_for(lambda: made.wake.voice_check_threshold == 0.35)
    said = [record.getMessage() for record in caplog.records if "your voice" in record.getMessage()]
    assert said == ["Checking it's your voice at 0.35 once a voice check's been trained"]


def test_the_voice_check_setting_lasts_through_a_restart_while_the_brain_is_away(brain, make, tmp_path):
    # 0 is the way out if the check stops the user, and the brain being away is when the
    # wake word alone dismisses an alarm.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("state", volumes={}, muted=False, voice_check=0)
    assert wait_for(lambda: made.wake.voice_check_threshold == 0)
    assert StateCopy(str(tmp_path / "state.json")).voice_check == 0

    brain.up = False
    restarted = make(start=False)
    assert restarted.wake.voice_check_threshold == 0


def test_whats_playing_is_told_to_the_wake_word(brain, make):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    assert made.wake.playing() is False
    # Over the voice check's window, and a little more, after it has stopped.
    assert made.speaker.lingers == satellite.OWN_SOUND_LINGERS

    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=1.0, kind="reply", paused=False)
    assert wait_for(lambda: made.speaker.streams())
    reply = made.speaker.streams()[0]
    assert made.wake.playing() is True
    reply.finish()
    assert made.wake.playing() is False

    # Paused music makes no sound.
    brain.say("play_stream", id="song-1", rate=44100, channels=2, volume=1.0, kind="music", paused=True)
    assert wait_for(lambda: len(made.speaker.streams()) == 2)
    assert made.wake.playing() is False


def test_an_alarm_ringing_from_the_copy_counts_as_its_own_sound(brain, make, tmp_path):
    # With the brain away, the wake word is the only way to dismiss it - so it's known
    # from the ringer itself, as well as from the speaker.
    brain.up = False
    AlarmCopy(str(tmp_path / "alarm_copy.json")).replace([entry(time.time() - 1)])
    made = make()
    assert wait_for(lambda: made.ringer.ringing)
    made.speaker.sounded_within = lambda seconds: False
    assert made.wake.playing() is True


def test_whats_playing_is_told_without_waiting_for_the_satellites_lock(brain, make):
    # The lock is held while the brain is sent to, which can take seconds - and the
    # wake word is asked on the listening thread, with the user waiting.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    told = []
    with made._lock:
        asking = threading.Thread(target=lambda: told.append(made.wake.playing()), daemon=True)
        asking.start()
        asking.join(timeout=1)
        assert told == [False]


def test_an_old_satellite_ignores_the_longest_request(tmp_path):
    copy = StateCopy(str(tmp_path / "state.json"))
    copy.update({"volumes": {"general": 0.5}, "muted": True, "longest_request": 20})

    assert copy.volume("general") == 0.5 and copy.muted is True
    assert StateCopy(str(tmp_path / "state.json")).volume("general") == 0.5


def test_the_recording_stops_after_10_seconds_until_the_brain_says_otherwise(brain, make):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: brain.messages("audio_end"))

    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "limit"}]
    assert sum(len(piece) for piece in brain.recordings()) == 10 * RATE
    assert wait_for(lambda: made.wake.listening)
    time.sleep(0.1)
    assert brain.kinds()[-1] == "audio_end"


def test_a_satellite_stopped_part_way_through_a_recording_tells_the_brain(brain, make):
    # So the brain isn't left waiting for the rest.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    made.stop()

    assert wait_for(lambda: made.exited and brain.messages("audio_end"))
    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "cancelled"}]


def test_a_dropped_connection_mid_recording_says_the_phrase(brain, make):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.drop()

    assert wait_for(lambda: PHRASE in made.speaker.files())
    (phrase,) = [playback for playback in made.speaker.playing if playback.filename == PHRASE]
    assert phrase.kind == "reply"
    # Nothing else will let the alarms ring again now.
    assert "announcement" not in made.speaker.silenced
    assert wait_for(lambda: made.wake.listening)


def noting_when_the_brain_is_forgotten(made):
    """An Event set once the satellite has done all it does on losing the brain."""
    forgotten = threading.Event()
    forget = made._forget_the_brain

    def forget_and_note():
        forget()
        forgotten.set()

    made._forget_the_brain = forget_and_note
    return forgotten


def test_losing_the_brain_stops_what_it_was_playing(brain, make):
    # Nothing is left to finish or stop it - and a stream would wait for more for good.
    made = make()
    forgotten = noting_when_the_brain_is_forgotten(made)
    assert wait_for(lambda: connected(made))
    brain.say("play_stream", id="music-1", rate=44100, channels=2, volume=0.5, kind="music", paused=False)
    brain.say("play_sound", id="chime-1", name="listening.wav", volume=0.4, kind="reply", start=0.0, length=None)
    assert wait_for(lambda: made.speaker.streams() and made.speaker.files())
    (music,) = made.speaker.streams()
    (chime,) = [playback for playback in made.speaker.playing if playback.filename]
    brain.drop()

    assert forgotten.wait(5)
    assert music.stopped and chime.stopped
    assert made._playing == {}


def test_losing_the_brain_after_the_recording_says_the_phrase(brain, make):
    # The brain had heard the user, and went before it answered - which was silence.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")
    assert wait_for(lambda: made.wake.listening)
    brain.drop()

    assert wait_for(lambda: PHRASE in made.speaker.files())
    assert "announcement" not in made.speaker.silenced


def test_losing_the_brain_once_it_has_answered_says_nothing(brain, make):
    made = make()
    forgotten = noting_when_the_brain_is_forgotten(made)
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")
    # The end of the turn, which lets back what the wake word silenced.
    brain.say("allow", kind="announcement")
    assert wait_for(lambda: made.wake.listening and "announcement" not in made.speaker.silenced)
    brain.drop()

    assert forgotten.wait(5)
    assert PHRASE not in made.speaker.files()


def test_a_turn_the_brain_ended_as_the_recording_hit_its_limit_stays_ended(brain, make):
    # The brain says the user has stopped, and ends its turn with nothing to say, all
    # while the last piece before the limit is being sent - so the recording's own end
    # comes after the brain's.
    made = make()
    forgotten = noting_when_the_brain_is_forgotten(made)
    assert wait_for(lambda: connected(made) and made.wake.listening)
    send = made.link.send
    limit = round(made.longest_request * RATE)
    sent = 0

    def send_ending_the_turn_first(kind, payload=b"", /, **fields):
        nonlocal sent
        if kind == "audio":
            sent += len(payload) // 2
            if sent >= limit:
                brain.say("stop_listening")
                brain.say("allow", kind="announcement")
                assert wait_for(lambda: "announcement" not in made.speaker.silenced)
        return send(kind, payload, **fields)

    made.link.send = send_ending_the_turn_first
    made.wake.say()
    assert wait_for(lambda: brain.messages("audio_end"))
    # Ended at the limit, so it's that branch which left the brain's turn alone.
    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "limit"}]
    assert wait_for(lambda: made.wake.listening)
    brain.drop()

    assert forgotten.wait(5)
    assert PHRASE not in made.speaker.files()


def test_a_recording_cut_off_at_its_limit_waits_for_the_brains_answer(brain, make):
    # Nobody said the user had stopped, so the turn is the satellite's to open - and the
    # brain going before it answers is silence, which gets the phrase.
    made = make()
    forgotten = noting_when_the_brain_is_forgotten(made)
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: brain.messages("audio_end"))
    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "limit"}]
    assert wait_for(lambda: made.wake.listening)
    brain.drop()

    assert forgotten.wait(5)
    assert PHRASE in made.speaker.files()


def test_losing_the_brain_during_a_follow_up_says_the_phrase_once(brain, make):
    made = make()
    forgotten = noting_when_the_brain_is_forgotten(made)
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")
    assert wait_for(lambda: made.wake.listening)
    # A question, and the answer to it on its way.
    sent = len(brain.recordings())
    brain.say("listen")
    assert wait_for(lambda: len(brain.recordings()) >= sent + 2)
    brain.drop()

    assert forgotten.wait(5)
    assert wait_for(lambda: PHRASE in made.speaker.files() and made.wake.listening)
    assert made.speaker.files().count(PHRASE) == 1


def test_the_wake_word_over_a_reply_stops_it_and_says_so(brain, make):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("play_stream", id="music-1", rate=44100, channels=2, volume=0.5, kind="music", paused=False)
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=0.8, kind="reply", paused=False)
    brain.say("stream_audio", np.array([1, 2, 3], np.int16).tobytes(), id="reply-1")
    assert wait_for(lambda: len(made.speaker.streams()) == 2 and made.speaker.streams()[1].pieces)
    music, reply = made.speaker.streams()

    made.wake.say()
    assert wait_for(lambda: brain.messages("played"))
    assert reply.stopped
    assert music.paused and not music.done
    assert "announcement" in made.speaker.silenced
    assert brain.messages("wake") == [{"type": "wake", "talked_over": True, "pre_roll": 4800, "recording": "wake-1"}]
    # The brain hears of the wake before the end of the reply it stopped.
    assert brain.kinds().index("wake") < brain.kinds().index("played")
    assert brain.messages("played") == [{"type": "played", "id": "reply-1", "stopped": True, "position": 3}]


def test_the_wake_word_stops_whats_playing_without_waiting_for_the_satellites_lock(brain, make):
    # The lock is held while the brain is sent to, which takes up to 2 seconds on a full
    # socket - and the reply, what rang and the music went on all that while.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("play_stream", id="music-1", rate=44100, channels=2, volume=0.5, kind="music", paused=False)
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=0.8, kind="reply", paused=False)
    brain.say("stream_audio", np.array([1, 2, 3], np.int16).tobytes(), id="reply-1")
    brain.say("play_sound", id="alarm-1", name="alarm_sound.wav", volume=1.0, kind="announcement",
              start=0.0, length=None)
    assert wait_for(lambda: len(made.speaker.streams()) == 2 and made.speaker.streams()[1].pieces
                    and made.speaker.files())
    music, reply = made.speaker.streams()
    (alarm,) = [playback for playback in made.speaker.playing if playback.filename]

    with made._lock:
        made.wake.say()
        assert wait_for(lambda: reply.stopped and alarm.stopped and music.paused, seconds=1)
        assert "announcement" in made.speaker.silenced

    # The brain still hears of the wake before the end of what it stopped.
    assert wait_for(lambda: len(brain.messages("played")) == 2)
    assert brain.messages("wake") == [{"type": "wake", "talked_over": True, "pre_roll": 4800, "recording": "wake-1"}]
    assert brain.kinds().index("wake") < brain.kinds().index("played")
    brain.say("stop_listening")


def test_what_the_wake_word_stops_is_told_after_the_wake_however_long_stopping_takes(brain, make):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=0.8, kind="reply", paused=False)
    brain.say("stream_audio", np.array([1, 2, 3], np.int16).tobytes(), id="reply-1")
    assert wait_for(lambda: made.speaker.streams() and made.speaker.streams()[0].pieces)
    silence = made.speaker.silence

    def slowly(kind):
        silence(kind)
        # Long enough for the end of the reply, stopped just before, to be told first,
        # were nothing holding it back.
        time.sleep(0.2)

    made.speaker.silence = slowly
    made.wake.say()

    assert wait_for(lambda: brain.messages("played"))
    assert brain.kinds().index("wake") < brain.kinds().index("played")
    brain.say("stop_listening")


def test_the_brain_asking_to_hear_an_answer_during_a_wake_sends_nothing_more(brain, make):
    # The brain finished asking a question as the wake word was said, so asked to hear
    # the answer while the wake's recording was being sent. That recording is all it
    # gets: sent again as a follow-up, it was 10 seconds of nobody talking, while the
    # wake word went unheard.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 3)
    brain.say("listen")
    brain.say("stop_listening")

    assert wait_for(lambda: made.wake.listening)
    sent = len(brain.recordings())
    time.sleep(0.1)
    assert len(brain.recordings()) == sent
    assert brain.messages("audio_end") == []


@pytest.mark.parametrize("stopped", ["listen-1", "wake-1"])
def test_a_wake_being_sent_as_the_brain_asks_for_an_answer_stops_as_either(brain, make, stopped):
    # Its recording is the answer, as above, so the brain stops it as the answer it asked
    # for, if that was listened to - or as the wake's, if the wake was.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 3)
    brain.say("listen", recording="listen-1")
    brain.say("stop_listening", recording=stopped)

    assert wait_for(lambda: made.wake.listening)
    sent = len(brain.recordings())
    time.sleep(0.1)
    assert len(brain.recordings()) == sent
    assert brain.messages("audio_end") == []


def test_a_stop_meant_for_a_recording_which_ran_out_leaves_the_next_one_going(brain, make):
    # The brain stopped listening to the first just as it reached its limit, and the
    # wake word was said again while that was on its way.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: brain.messages("audio_end"))
    # Longer, so the second can't reach its limit before the brain stops it.
    brain.say("state", volumes={}, muted=False, longest_request=30)
    assert wait_for(lambda: made.longest_request == 30 and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.messages("wake")) == 2)
    sent = len(brain.recordings())
    brain.say("stop_listening", recording="wake-1")

    assert wait_for(lambda: len(brain.recordings()) >= sent + 5)
    assert not made.wake.listening
    brain.say("stop_listening", recording="wake-2")
    assert wait_for(lambda: made.wake.listening)
    assert len(brain.messages("audio_end")) == 1
    assert [wake["recording"] for wake in brain.messages("wake")] == ["wake-1", "wake-2"]


def test_a_follow_up_is_known_by_the_number_the_brain_gave_it(brain, make):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("listen", recording="listen-4")
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    # Meant for another recording, which has ended.
    brain.say("stop_listening", recording="wake-9")
    sent = len(brain.recordings())
    assert wait_for(lambda: len(brain.recordings()) >= sent + 3)

    brain.say("stop_listening", recording="listen-4")
    assert wait_for(lambda: made.wake.listening)
    assert brain.messages("audio_end") == []


def test_a_brain_which_doesnt_say_which_recording_stops_whichever_is_being_sent(brain, make):
    # Today's brain, whose listen and stop_listening carry no number.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")
    assert wait_for(lambda: made.wake.listening)

    sent = len(brain.recordings())
    brain.say("listen")
    assert wait_for(lambda: len(brain.recordings()) >= sent + 2)
    brain.say("stop_listening")
    assert wait_for(lambda: made.wake.listening)
    assert brain.messages("audio_end") == []


def test_a_recording_numbered_other_than_in_words_is_taken_as_unnumbered(brain, make):
    # A brain whose number isn't words is treated as one which doesn't number them, so
    # its stop_listening stops whichever recording is being sent rather than none.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening", recording=7)
    assert wait_for(lambda: made.wake.listening)

    sent = len(brain.recordings())
    brain.say("listen", recording=7)
    assert wait_for(lambda: len(brain.recordings()) >= sent + 2)
    brain.say("stop_listening", recording=7)
    assert wait_for(lambda: made.wake.listening)
    assert brain.messages("audio_end") == []


def test_a_wake_while_streaming_starts_nothing_new(brain, make):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    heard_at = made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    assert not made.wake.listening
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 5)
    brain.say("stop_listening")
    assert wait_for(lambda: made.wake.listening)
    time.sleep(0.1)

    assert len(brain.messages("wake")) == 1
    # One recording, unbroken.
    recorded = np.concatenate(brain.recordings())
    assert np.array_equal(recorded, samples(heard_at - 4800, heard_at - 4800 + len(recorded)))


def test_a_stream_from_the_brain_plays_and_is_reported_done(brain, make):
    made = make()
    assert wait_for(lambda: brain.hellos)
    stereo = np.array([[1000, -1000], [2000, -2000], [3000, -3000], [4000, -4000]], np.int16)
    brain.say("play_stream", id="reply-1", rate=22050, channels=2, volume=0.5, kind="reply", paused=False)
    brain.say("stream_audio", stereo[:2].tobytes(), id="reply-1")
    brain.say("stream_audio", stereo[2:].tobytes(), id="reply-1")
    assert wait_for(lambda: made.speaker.streams() and len(made.speaker.streams()[0].pieces) == 2)
    reply = made.speaker.streams()[0]
    assert (reply.kind, reply.volume, reply.sample_rate, reply.paused) == ("reply", 0.5, 22050, False)
    assert reply.pieces[0].dtype == np.float32 and reply.pieces[0].shape == (2, 2)
    assert np.allclose(np.concatenate(reply.pieces), stereo / 32768)

    # It plays on until the brain says that's the end of it.
    time.sleep(0.05)
    assert not reply.done and brain.messages("played") == []
    brain.say("stream_end", id="reply-1")
    assert wait_for(lambda: brain.messages("played"))
    assert brain.messages("played") == [{"type": "played", "id": "reply-1", "stopped": False, "position": 4}]

    # A sound, by name, from the satellite's own.
    brain.say("play_sound", id="chime-1", name="listening.wav", volume=0.4, kind="reply", start=0.0, length=None)
    assert wait_for(lambda: made.speaker.files())
    (chime,) = [playback for playback in made.speaker.playing if playback.filename]
    assert (chime.filename, chime.volume) == (os.path.join(paths.SOUNDS_DIR, "listening.wav"), 0.4)
    chime.finish()
    assert wait_for(lambda: len(brain.messages("played")) == 2)
    assert brain.messages("played")[1] == {"type": "played", "id": "chime-1", "stopped": False, "position": 0}

    # Music says how far it's got as it plays, and is paused, turned down and stopped
    # as the brain says.
    brain.say("play_stream", id="music-1", rate=44100, channels=2, volume=0.6, kind="music", paused=False)
    assert wait_for(lambda: len(brain.messages("progress")) >= 2)
    assert brain.messages("progress")[0] == {"type": "progress", "id": "music-1", "position": 0}
    music = made.speaker.streams()[1]
    brain.say("set_playback", id="music-1", paused=True, volume=0.2)
    assert wait_for(lambda: music.paused and music.volume == 0.2)
    brain.say("stop", kinds=["music"])
    assert wait_for(lambda: len(brain.messages("played")) == 3)
    assert brain.messages("played")[2] == {"type": "played", "id": "music-1", "stopped": True, "position": 0}

    # One which has ended is the satellite's to forget - the brain's word on it is ignored.
    brain.say("set_playback", id="music-1", paused=False)
    time.sleep(0.05)
    assert music.paused


def test_set_playback_without_a_fade_jumps_as_before(brain, make):
    made = make()
    assert wait_for(lambda: brain.hellos)
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=1.0, kind="reply", paused=False)
    assert wait_for(lambda: made.speaker.streams())
    (reply,) = made.speaker.streams()

    brain.say("set_playback", id="reply-1", volume=0.3)
    assert wait_for(lambda: reply.volume == 0.3)
    assert reply.fades == []

    # A fade which isn't a number is as good as none, and a fade is only to a volume.
    for fade in ("slow", True, None, float("inf")):
        brain.say("set_playback", id="reply-1", volume=0.6, fade=fade)
        assert wait_for(lambda: reply.volume == 0.6)
        brain.say("set_playback", id="reply-1", volume=0.2)
        assert wait_for(lambda: reply.volume == 0.2)
    assert reply.fades == []

    brain.say("set_playback", id="reply-1", volume=0.9, fade=0.05)
    assert wait_for(lambda: reply.fades)
    assert reply.fades == [(0.9, 0.05)]
    assert reply.volume == 0.2


def test_the_brain_can_stop_one_playback_and_leave_the_rest_of_its_kind(brain, make):
    made = make()
    assert wait_for(lambda: brain.hellos)
    brain.say("play_sound", id="beep-1", name="volume_beep.wav", volume=0.5, kind="reply", start=0.0, length=None)
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=1.0, kind="reply", paused=False)
    assert wait_for(lambda: made.speaker.files() and made.speaker.streams())
    (beep,) = [playback for playback in made.speaker.playing if playback.filename]
    (reply,) = made.speaker.streams()

    brain.say("stop", id="beep-1")
    assert wait_for(lambda: brain.messages("played"))
    assert brain.messages("played") == [{"type": "played", "id": "beep-1", "stopped": True, "position": 0}]
    assert beep.stopped
    assert not reply.done

    # One which has already ended, or never played, is left as it is.
    brain.say("stop", id="beep-1")
    brain.say("stop", id="never-played")
    time.sleep(0.05)
    assert not reply.done
    assert len(brain.messages("played")) == 1


def test_the_brain_can_silence_a_kind_of_sound_and_let_it_back(brain, make):
    made = make()
    assert wait_for(lambda: connected(made))
    brain.say("play_sound", id="alarm-1", name="alarm_sound.wav", volume=1.0, kind="announcement",
              start=0.0, length=None)
    assert wait_for(lambda: made.speaker.files())
    (alarm,) = [playback for playback in made.speaker.playing if playback.filename]

    brain.say("silence", kind="announcement")
    assert wait_for(lambda: alarm.stopped and "announcement" in made.speaker.silenced)
    brain.say("allow", kind="announcement")
    assert wait_for(lambda: "announcement" not in made.speaker.silenced)


def test_a_sound_which_cant_be_played_is_told_played_at_once(brain, make):
    # So the brain doesn't wait for it to finish.
    made = make()
    assert wait_for(lambda: connected(made))
    play_file = made.speaker.play_file
    made.speaker.play_file = lambda filename, **details: (None if filename.endswith("missing.wav")
                                                          else play_file(filename, **details))
    brain.say("play_sound", id="sound-1", name="missing.wav", volume=1.0, kind="reply", start=0.0, length=None)

    assert wait_for(lambda: brain.messages("played"))
    assert brain.messages("played") == [{"type": "played", "id": "sound-1", "stopped": False, "position": 0}]
    assert made._playing == {}


def test_with_no_brain_the_wake_word_gets_the_phrase(brain, make):
    brain.up = False
    made = make()
    assert wait_for(lambda: made.wake.listening)
    made.wake.say()

    assert wait_for(lambda: PHRASE in made.speaker.files())
    assert brain.hellos == []
    assert "announcement" not in made.speaker.silenced


def test_with_no_brain_due_alarms_ring_and_the_wake_word_dismisses_them(brain, make, tmp_path):
    brain.up = False
    AlarmCopy(str(tmp_path / "alarm_copy.json")).replace([entry(time.time() - 1)])
    made = make()
    alarm = os.path.join(paths.SOUNDS_DIR, "alarm_sound.wav")
    assert wait_for(lambda: alarm in made.speaker.files())
    assert made.ringer.ringing
    assert wait_for(lambda: made.wake.listening)
    made.wake.say()

    # Listening again, as the satellite does once it has done all the wake word does -
    # it lets the announcements back only after the ringing has stopped.
    assert wait_for(lambda: not made.ringer.ringing and made.wake.listening)
    # The ringer stops its rings and only then has the copy record them as dismissed, so the record is waited for.
    assert wait_for(lambda: made.alarms.away_report() == {"rang": ["alarm-1@1729587600"],
                                                          "dismissed": ["alarm-1@1729587600"]})
    # Dismissing is all the wake word does.
    assert PHRASE not in made.speaker.files()
    assert "announcement" not in made.speaker.silenced


def test_a_check_of_the_alarm_copy_which_fails_is_logged_with_where_it_failed(brain, make, caplog):
    brain.up = False
    made = make(start=False)

    def broken(now):
        raise RuntimeError("The copy can't be read")

    made.ringer.check = broken
    with caplog.at_level(logging.ERROR, logger="satellite"):
        make.begin(made)
        # Waits on the text itself. pytest puts a record in caplog.records before it formats
        # the record and writes its text, so a wait on the records could end, on another
        # thread, before the text was there. The text, traceback and all, is written at once.
        assert wait_for(lambda: "Couldn't check the alarm copy" in caplog.text
                        and "The copy can't be read" in caplog.text)

    record = next(record for record in caplog.records if "Couldn't check the alarm copy" in record.getMessage())
    assert record.exc_info is not None


def test_telling_the_brain_the_echo_canceller_is_ready_failing_is_logged_as_that(brain, make, caplog):
    # On the same thread, each second, as the check of the alarm copy - which still goes on.
    brain.up = False
    made = make(start=False)
    checked = []
    made.ringer.check = checked.append

    def broken():
        raise RuntimeError("no canceller")

    made._tell_echo_ready = broken
    with caplog.at_level(logging.ERROR, logger="satellite"):
        make.begin(made)
        assert wait_for(lambda: "Couldn't tell the brain whether the echo canceller is ready" in caplog.text)
    assert "Couldn't check the alarm copy" not in caplog.text
    assert wait_for(lambda: checked)


def test_the_brains_copy_of_the_alarms_is_kept(brain, make, tmp_path):
    made = make()
    assert wait_for(lambda: connected(made))
    brain.say("alarms", entries=[entry(1729587600.0)])

    assert wait_for(lambda: made.alarms.due(1729587601.0))
    assert AlarmCopy(str(tmp_path / "alarm_copy.json")).due(1729587601.0) == [entry(1729587600.0)]


def test_the_brains_phrase_is_kept_and_said_once_the_brain_is_gone(brain, make, tmp_path):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("phrase", b"\x00\x00" * 100, rate=22050)
    assert wait_for(lambda: (tmp_path / "phrase.wav").exists())
    brain.drop()
    assert wait_for(lambda: not made.link.connected and made.wake.listening)

    made.wake.say()
    assert wait_for(lambda: str(tmp_path / "phrase.wav") in made.speaker.files())
    assert PHRASE not in made.speaker.files()


def test_the_away_report_is_sent_on_connecting(brain, make, tmp_path):
    brain.up = False
    # The last run never stopped properly.
    (tmp_path / "running").write_text("{}")
    AlarmCopy(str(tmp_path / "alarm_copy.json")).replace([entry(time.time() - 1)])
    made = make()
    assert wait_for(lambda: made.ringer.ringing)

    brain.up = True
    assert wait_for(lambda: brain.messages("away"))
    # Not dismissed, and still ringing - so the brain takes the ringing over.
    assert brain.messages("away") == [{"type": "away", "rang": ["alarm-1@1729587600"], "dismissed": [],
                                       "ringing": ["alarm-1@1729587600"]}]
    nonces = brain.hellos[0].pop("nonces")
    assert len(nonces) == 2 and nonces[0] != nonces[1] and all(isinstance(n, str) for n in nonces)
    assert brain.hellos == [{"name": "bedroom", "hostname": socket.gethostname(), "sample_rate": 48000,
                             "unclean": True, "speaker": None,
                             "push_to_talk": False, "machine": "pi", "saves_notes": False,
                             "media_controls": False, "opens": False, "system_volume": False,
                             "approves": False, "conversations": True, "fresh": True, "slept": False,
                             "wake_word": "Hey Nova", "wake_stand_in": False, "checks_voice": True,
                             "feishin": False, "app": None, "drive": None, "version": None, "updates": False,
                             "update_format": None}]


def test_the_satellite_says_what_its_wake_word_really_is(brain, make, monkeypatch):
    # The brain took its own wake word off the front of what every satellite heard, and the
    # page said it, whatever the satellite was listening for.
    class OnTheStandIn(FakeWake):
        wake_word_phrase = "Hey Jarvis"
        stand_in = True

    monkeypatch.setattr(satellite, "WakeWordDetector", OnTheStandIn)
    brain.up = True
    make()
    assert wait_for(lambda: brain.hellos)
    assert (brain.hellos[0]["wake_word"], brain.hellos[0]["wake_stand_in"]) == ("Hey Jarvis", True)


def test_a_satellite_pressed_to_talk_says_no_wake_word(brain, make):
    brain.up = True
    make(satellite={"trigger": "push_to_talk"})
    assert wait_for(lambda: brain.hellos)
    assert (brain.hellos[0]["wake_word"], brain.hellos[0]["wake_stand_in"]) == (None, False)
    # Nor anything of a voice check, which it has no wake word to check.
    assert brain.hellos[0]["checks_voice"] is None


def test_a_satellite_with_no_voice_check_trained_says_so(brain, make, monkeypatch):
    # Only its own log said so, and the page showed the setting as if a check were running.
    class Unchecked(FakeWake):
        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            self.voice_check = None

    monkeypatch.setattr(satellite, "WakeWordDetector", Unchecked)
    brain.up = True
    make()
    assert wait_for(lambda: brain.hellos)
    assert brain.hellos[0]["checks_voice"] is False


def test_the_satellite_says_fresh_only_in_its_first_connection_since_it_started(brain, make):
    # So a brain restarting, or a dropped link, doesn't have every speaker chime again.
    made = make()
    assert wait_for(lambda: len(brain.hellos) == 1 and connected(made))
    brain.sockets[-1].shutdown(socket.SHUT_RDWR)
    assert wait_for(lambda: len(brain.hellos) == 2 and connected(made))
    assert [hello["fresh"] for hello in brain.hellos] == [True, False]


def test_the_satellite_tells_the_brain_its_spotify_speaker(brain, make):
    # The name its setup gave raspotify, from its own settings - so the brain plays
    # its Spotify there, rather than on the brain's own speaker name.
    make(spotify={"device_name": "Bedroom Pi"})
    assert wait_for(lambda: brain.hellos)
    assert brain.hellos[0]["speaker"] == "Bedroom Pi"


@pytest.mark.parametrize("device_name", [datetime.date(2026, 10, 26), {"Bedroom Pi"}, 7, "x" * 65],
                         ids=["date", "set", "number", "too-long"])
def test_a_speaker_the_brain_cant_take_is_left_out(brain, make, caplog, device_name):
    # A hand edit such as an unquoted device_name: 2026-10-26, which YAML reads as a
    # date - which would stop the hello being sent at all, and so stop every connect.
    with caplog.at_level("WARNING", logger="satellite"):
        made = make(spotify={"device_name": device_name})
    assert wait_for(lambda: brain.hellos)

    assert brain.hellos[0]["speaker"] is None
    assert made.spotify_speaker is None
    assert len([record for record in caplog.records if "device_name" in record.getMessage()]) == 1
    # Up to 64 characters is sent as it is.
    assert make(name="kitchen", spotify={"device_name": "x" * 64}).spotify_speaker == "x" * 64


def ringing_as_the_brain_comes_back(brain, make, tmp_path):
    """
    A satellite ringing an alarm from its copy as it reaches the brain again, once it
    has told the brain so and done all it does on connecting.
    """
    brain.up = False
    AlarmCopy(str(tmp_path / "alarm_copy.json")).replace([entry(time.time() - 1)])
    made = make()
    assert wait_for(lambda: made.ringer.ringing)
    brain.up = True
    assert wait_for(lambda: brain.messages("away"))
    # It tells the brain under the lock, so has finished connecting once it's free.
    with made._lock:
        pass
    return made


def test_whats_ringing_is_only_handed_over_once_the_brain_says_it_has_it(brain, make, tmp_path):
    # Quietened and forgotten as soon as the brain had been told, an alarm stopped early
    # if the brain was lost before it had saved what it was told - as the next brain
    # never heard it was still ringing.
    made = ringing_as_the_brain_comes_back(brain, make, tmp_path)
    assert made.ringer.ringing
    assert made.alarms.away_report() == {"rang": ["alarm-1@1729587600"], "dismissed": []}

    brain.say("away_settled")
    assert wait_for(lambda: not made.ringer.ringing)
    assert made.alarms.away_report() == {"rang": [], "dismissed": []}


def test_only_what_the_brain_was_told_is_forgotten_once_it_has_it(brain, make, tmp_path):
    made = ringing_as_the_brain_comes_back(brain, make, tmp_path)
    # Dismissed before the brain says it has it, so after the brain was told.
    assert wait_for(lambda: made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: made.alarms.away_report()["dismissed"])

    brain.say("away_settled")
    assert wait_for(lambda: not made.alarms.away_report()["rang"])
    assert made.alarms.away_report() == {"rang": [], "dismissed": ["alarm-1@1729587600"]}


def test_a_brain_lost_before_it_says_it_has_it_leaves_the_satellite_ringing(brain, make, tmp_path):
    made = ringing_as_the_brain_comes_back(brain, make, tmp_path)
    told = brain.messages("away")[0]
    brain.drop()
    assert wait_for(lambda: not made.link.connected)

    # As while the brain is away - so the next brain is told it all again.
    assert made.ringer.ringing
    assert made.alarms.away_report() == {"rang": ["alarm-1@1729587600"], "dismissed": []}
    brain.up = True
    assert wait_for(lambda: len(brain.messages("away")) == 2)
    assert brain.messages("away")[1] == told


def test_a_brain_which_never_says_it_has_it_is_given_up_on(brain, make, tmp_path, monkeypatch):
    # One whose wait for the report ran out before it arrived never applies it, and
    # one stuck part way through still answers pings - so neither is noticed otherwise.
    monkeypatch.setattr(satellite, "SETTLE_WAIT", 0.2)
    made = ringing_as_the_brain_comes_back(brain, make, tmp_path)
    told = brain.messages("away")[0]

    # Dropped, and connected again, ringing on meanwhile - and the brain told it all again.
    assert wait_for(lambda: len(brain.messages("away")) >= 2)
    assert len(brain.hellos) >= 2
    assert made.ringer.ringing
    assert brain.messages("away")[1] == told


def test_what_the_brain_took_over_rings_from_the_copy_again_if_the_brain_goes(brain, make, tmp_path):
    # The brain was ringing it too, so its copy still lists it - which kept it marked as
    # rung, and a brain lost while it rang it left it silent on both sides.
    made = ringing_as_the_brain_comes_back(brain, make, tmp_path)
    brain.say("alarms", entries=[entry(time.time() - 1)])
    brain.say("away_settled")
    assert wait_for(lambda: not made.ringer.ringing)

    brain.drop()
    assert wait_for(lambda: made.ringer.ringing_ids() == ["alarm-1@1729587600"])


def test_a_satellite_restarted_while_ringing_rings_on_and_says_so(brain, make, tmp_path):
    # Its watchdog, a crash or the power, with the brain away. It knew only that the
    # alarm had rung, so rang it no more - and the brain, told just that, neither rang
    # it nor said it had been missed.
    brain.up = False
    AlarmCopy(str(tmp_path / "alarm_copy.json")).replace([entry(time.time() - 1)])
    made = make()
    assert wait_for(lambda: made.ringer.ringing)
    made.stop()
    assert wait_for(lambda: made.exited)

    again = make()
    assert wait_for(lambda: again.ringer.ringing_ids() == ["alarm-1@1729587600"])
    brain.up = True
    assert wait_for(lambda: brain.messages("away"))
    assert brain.messages("away")[0]["ringing"] == ["alarm-1@1729587600"]


def test_a_satellite_restarted_once_its_ring_would_have_ended_doesnt_ring_again(brain, make, tmp_path):
    brain.up = False
    due = time.time() - fallback.RING_LIMIT - 1
    copy = AlarmCopy(str(tmp_path / "alarm_copy.json"))
    copy.replace([entry(due)])
    # Left going as the satellite stopped, that long ago.
    copy.rang(entry(due), due)

    made = make()
    brain.up = True
    assert wait_for(lambda: brain.messages("away"))
    assert brain.messages("away")[0]["ringing"] == [] and not made.ringer.ringing


def test_mute_from_the_brain_stops_the_wake_word(brain, make, tmp_path):
    StateCopy(str(tmp_path / "state.json")).update({"volumes": {}, "muted": True})
    made = make(start=False)
    # Muted from the start, before there's any brain to say so.
    assert made.wake.muted is True
    make.begin(made)
    assert wait_for(lambda: brain.hellos)

    brain.say("state", volumes={"general": 0.5, "alarm": 0.6, "music": 0.7}, muted=False)
    assert wait_for(lambda: made.wake.muted is False)
    brain.say("state", volumes={"general": 0.5, "alarm": 0.6, "music": 0.7}, muted=True)
    assert wait_for(lambda: made.wake.muted is True)
    assert StateCopy(str(tmp_path / "state.json")).volume("general") == 0.5

    assert wait_for(lambda: made.wake.listening)
    made.wake.say()
    time.sleep(0.1)
    assert brain.messages("wake") == []


class FakeClips:
    """Keeps what it's handed - or, once told to, raises as it's handed it."""

    def __init__(self, microphone, muted, **settings):
        self.microphone = microphone
        self.muted = muted
        self.settings = settings
        self.kept = []
        self.failure = None

    def keep(self, heard_at, score):
        self.kept.append((heard_at, score))
        if self.failure is not None:
            raise self.failure


def test_a_wake_hands_its_position_and_score_over_to_be_kept(brain, make, monkeypatch):
    monkeypatch.setattr(satellite, "WakeClips", FakeClips)
    made = make(wake_clips={"keep": True, "most": 7})
    assert wait_for(lambda: connected(made) and made.wake.listening)
    heard_at = made.wake.say()
    assert wait_for(lambda: made.clips.kept)
    brain.say("stop_listening")

    assert made.clips.kept == [(heard_at, 0.9)]
    assert made.clips.microphone is made.microphone
    assert made.clips.settings == {"most": 7}


@pytest.mark.parametrize("sections", [{}, {"wake_clips": {"keep": False, "most": 400}}])
def test_with_clips_switched_off_nothing_is_kept(brain, make, tmp_path, sections):
    made = make(**sections)
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: brain.recordings())
    brain.say("stop_listening")
    # Long enough for a clip to have been finished, at the fake microphone's speed.
    time.sleep(0.2)

    assert made.clips is None
    assert not (tmp_path / "clips").exists()


def test_a_wake_keeps_a_clip_with_nothing_but_those_seconds_in_it(brain, make, tmp_path):
    made = make(wake_clips={"keep": True, "most": 400})
    assert wait_for(lambda: connected(made) and made.wake.listening)
    # Past the first two seconds, so there's all of a clip to keep.
    assert wait_for(lambda: made.microphone.position > 3 * RATE)
    heard_at = made.wake.say()
    assert wait_for(lambda: (tmp_path / "clips").exists() and os.listdir(tmp_path / "clips"))
    brain.say("stop_listening")
    assert wait_for(lambda: not made.clips._keeping.locked())

    (name,) = os.listdir(tmp_path / "clips")
    assert name.endswith("-0.90.wav")
    with wave.open(str(tmp_path / "clips" / name), "rb") as file:
        audio = np.frombuffer(file.readframes(file.getnframes()), np.int16)
    assert np.array_equal(audio, samples(heard_at - 2 * RATE, heard_at + RATE))


def test_a_muted_satellite_keeps_nothing(brain, make, tmp_path):
    StateCopy(str(tmp_path / "state.json")).update({"volumes": {}, "muted": True})
    made = make(wake_clips={"keep": True, "most": 400})
    assert wait_for(lambda: made.wake.listening)
    made.wake.say()
    time.sleep(0.2)

    assert not (tmp_path / "clips").exists()


@pytest.fixture
def real_time(monkeypatch):
    """Has the fake microphone hear at the speed the real one does, so a second lasts one."""
    monkeypatch.setitem(globals(), "SPEED", 1)


def wake_clip_files(tmp_path):
    return [name for name in os.listdir(tmp_path / "clips") if name.endswith(".wav")]


def set_mute(brain, made, muted):
    brain.say("state", volumes={}, muted=muted)
    assert wait_for(lambda: made.wake.muted is muted)


def test_a_wake_just_after_unmuting_keeps_nothing_and_goes_on_as_usual(brain, make, monkeypatch, caplog, real_time):
    monkeypatch.setattr(satellite, "WakeClips", FakeClips)
    made = make(wake_clips={"keep": True, "most": 400})
    assert wait_for(lambda: connected(made) and made.wake.listening)
    set_mute(brain, made, True)
    set_mute(brain, made, False)
    with caplog.at_level(logging.INFO, logger="satellite"):
        made.wake.say()
        assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")

    assert made.clips.kept == []
    assert "Wake clip not kept, muted" in [record.getMessage() for record in caplog.records]


def test_a_wake_long_enough_after_unmuting_is_kept(brain, make, monkeypatch):
    monkeypatch.setattr(satellite, "WakeClips", FakeClips)
    made = make(wake_clips={"keep": True, "most": 400})
    assert wait_for(lambda: connected(made) and made.wake.listening)
    set_mute(brain, made, True)
    set_mute(brain, made, False)
    unmuted_at = made.microphone.position
    # The 2 seconds before the wake, the margin an unmute is given, and a moment.
    assert wait_for(lambda: made.microphone.position > unmuted_at + 2 * RATE + 4800 + RATE // 10)
    heard_at = made.wake.say()
    assert wait_for(lambda: made.clips.kept)
    brain.say("stop_listening")

    assert made.clips.kept == [(heard_at, 0.9)]


def test_an_unmute_is_noted_0_3_s_late_for_the_audio_still_on_its_way(brain, make, real_time):
    made = make(wake_clips={"keep": True, "most": 400})
    assert wait_for(lambda: connected(made) and made.wake.listening)
    set_mute(brain, made, True)
    before = made.microphone.position
    set_mute(brain, made, False)
    after = made.microphone.position

    assert before + 4800 <= made._unmuted_at <= after + 4800


def test_what_counts_as_muted_ends_0_3_s_past_the_position_of_the_unmute(brain, make):
    made = make(wake_clips={"keep": True, "most": 400})
    assert wait_for(lambda: connected(made) and made.wake.listening)
    assert made.clips.muted(0) is False
    set_mute(brain, made, True)
    assert made.clips.muted(made.microphone.position + RATE) is True
    set_mute(brain, made, False)
    unmuted_at = made._unmuted_at

    assert unmuted_at > 0
    assert made.clips.muted(unmuted_at - 1) is True
    assert made.clips.muted(unmuted_at) is False


def test_a_state_which_doesnt_unmute_moves_nothing(brain, make):
    # The brain sends its state whole, for a volume as much as for a mute.
    made = make(wake_clips={"keep": True, "most": 400})
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("state", volumes={}, muted=False, longest_request=12)
    assert wait_for(lambda: made.longest_request == 12)
    assert made._unmuted_at == 0

    set_mute(brain, made, True)
    set_mute(brain, made, False)
    unmuted_at = made._unmuted_at
    brain.say("state", volumes={}, muted=False, longest_request=13)
    assert wait_for(lambda: made.longest_request == 13)

    assert made._unmuted_at == unmuted_at


def test_a_mute_in_the_second_after_a_wake_keeps_nothing(brain, make, tmp_path, real_time):
    made = make(wake_clips={"keep": True, "most": 400})
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: made.clips._keeping.locked())
    set_mute(brain, made, True)
    assert wait_for(lambda: not made.clips._keeping.locked())
    brain.say("stop_listening")

    assert wake_clip_files(tmp_path) == []


def test_a_mute_whose_message_lands_just_after_the_clip_was_heard_keeps_nothing(brain, make, tmp_path, monkeypatch):
    # The clip's wait for news of a mute lasts until the mute has landed, rather than the
    # mute having to land inside its half a second.
    made = make(wake_clips={"keep": True, "most": 400})
    waiting, landed = threading.Event(), threading.Event()
    real_sleep = time.sleep

    def sleep(seconds):
        if threading.current_thread().name == "wake-clip" and seconds == wake_clips.MUTE_NEWS_SECONDS:
            waiting.set()
            landed.wait(timeout=5)
        else:
            real_sleep(seconds)

    monkeypatch.setattr(wake_clips.time, "sleep", sleep)
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    # All of the clip heard and read by now.
    assert waiting.wait(timeout=5)
    set_mute(brain, made, True)
    landed.set()
    assert wait_for(lambda: not made.clips._keeping.locked())
    brain.say("stop_listening")

    assert wake_clip_files(tmp_path) == []


def test_a_satellite_keeping_clips_says_so_as_it_starts(brain, make, tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger="voice_assistant.wake_clips"):
        make(start=False, wake_clips={"keep": True, "most": 400})

    assert str(tmp_path / "clips") in caplog.text


def test_a_satellite_not_keeping_clips_says_nothing_of_them(brain, make, caplog):
    with caplog.at_level(logging.INFO, logger="voice_assistant.wake_clips"):
        make(start=False)

    assert caplog.records == []


def test_a_mute_and_unmute_both_in_the_second_after_a_wake_keep_nothing(brain, make, tmp_path, real_time):
    # Unmuted again by the time the clip looks, so asking whether it's muted now isn't enough.
    made = make(wake_clips={"keep": True, "most": 400})
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: made.clips._keeping.locked())
    set_mute(brain, made, True)
    set_mute(brain, made, False)
    assert made.clips._keeping.locked()
    assert wait_for(lambda: not made.clips._keeping.locked())
    brain.say("stop_listening")

    assert wake_clip_files(tmp_path) == []


def test_clips_which_raise_leave_the_wake_going(brain, make, monkeypatch, caplog):
    monkeypatch.setattr(satellite, "WakeClips", FakeClips)
    made = make(wake_clips={"keep": True, "most": 400})
    made.clips.failure = RuntimeError("Nothing can be kept")
    assert wait_for(lambda: connected(made) and made.wake.listening)
    heard_at = made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")

    assert brain.messages("wake") == [{"type": "wake", "talked_over": False, "pre_roll": 4800, "recording": "wake-1"}]
    assert np.array_equal(brain.recordings()[0], samples(heard_at - 4800, heard_at))
    assert "Nothing can be kept" in caplog.text


def test_a_restart_from_the_brain_exits_for_systemd_to_start_it_again(brain, make, tmp_path):
    made = make(name="")
    assert wait_for(lambda: brain.hellos)
    assert brain.hellos[0]["name"] == socket.gethostname()
    brain.say("restart")

    assert wait_for(lambda: made.exited)
    assert made.exited == [1]
    # Asked to, so it stopped properly.
    assert not (tmp_path / "running").exists()


def test_a_restart_from_the_brain_is_heard_while_listening_keeps_failing(brain, make):
    # Which is when Home Assistant's Restart is needed most - and it was only looked
    # for once listening had worked.
    made = make(start=False)

    def broken(until=None):
        raise RuntimeError("The microphone has gone")

    made.wake.listen_once = broken
    make.begin(made)
    assert wait_for(lambda: brain.hellos)
    brain.say("restart")

    assert wait_for(lambda: made.exited)
    assert made.exited == [1]


def test_push_to_talk_makes_no_wake_word_or_clips(brain, make, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("Made for a push-to-talk satellite")

    monkeypatch.setattr(satellite, "WakeWordDetector", refuse)
    monkeypatch.setattr(satellite, "WakeClips", refuse)
    made = make(satellite={"trigger": "push_to_talk"}, wake_clips={"keep": True})
    assert made.push_to_talk is True
    assert made.wake is None and made.clips is None
    assert wait_for(lambda: brain.hellos)
    assert brain.hellos[0]["push_to_talk"] is True


def test_push_to_talk_takes_state_without_a_wake_word(brain, make, caplog):
    made = make(satellite={"trigger": "push_to_talk"})
    assert made.wake is None
    assert wait_for(lambda: connected(made))
    with caplog.at_level("ERROR"):
        brain.say("state", volumes={"general": 0.5}, muted=True, wake_confidence=0.75, voice_check=0.6)
        assert wait_for(lambda: made.state.muted is True)
        assert made.state.volume("general") == 0.5
        # Unmuted again, which a satellite with a wake word notes the position of.
        brain.say("state", volumes={"general": 0.25}, muted=False, wake_confidence=0.75, voice_check=0.6)
        assert wait_for(lambda: made.state.volume("general") == 0.25)
        assert made.state.muted is False
        # The link logs a handler which fails and carries on, with the state already stored
        # - so one more state, handled after both of those, shows they went through whole.
        brain.say("state", volumes={"general": 0.75}, muted=False)
        assert wait_for(lambda: made.state.volume("general") == 0.75)
    assert not [record.getMessage() for record in caplog.records if "failed" in record.getMessage()]


def test_a_push_to_talk_satellite_sends_the_follow_up_the_brain_asks_for(brain, make):
    made = make(satellite={"trigger": "push_to_talk"})
    assert made.wake is None
    assert wait_for(lambda: connected(made))
    brain.say("listen", recording="listen-1")
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening", recording="listen-1")


def pressable(brain, make, **sections):
    """A push-to-talk satellite which has reached the brain."""
    made = make(satellite={"trigger": "push_to_talk"}, **sections)
    assert made.wake is None
    assert wait_for(lambda: connected(made))
    return made


def test_a_press_starts_a_recording(brain, make):
    made = pressable(brain, make)
    brain.say("state", volumes={"general": 0.5}, muted=False)
    assert wait_for(lambda: made.state.volume("general") == 0.5)
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")

    # Nothing from before the press, and saying it was one.
    assert brain.messages("wake") == [{"type": "wake", "talked_over": False, "pre_roll": 0, "recording": "wake-1",
                                       "pressed": True}]
    assert brain.kinds().index("wake") < brain.kinds().index("audio")
    # The press's own sound, at once and from here, at the general volume.
    assert made.speaker.files() == [os.path.join(made.sounds_folder, "listening.wav")]
    assert made.speaker.playing[0].volume == 0.5
    # Not the short piece of audio before a wake word's recording.
    assert all(len(piece) == 1600 for piece in brain.recordings()[:2])


def test_a_press_makes_a_recording_each_time(brain, make):
    made = pressable(brain, make)
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 1)
    brain.say("stop_listening", recording="wake-1")
    assert wait_for(lambda: made._recording is None)
    made._pressed()
    assert wait_for(lambda: len(brain.messages("wake")) == 2)
    assert [message["recording"] for message in brain.messages("wake")] == ["wake-1", "wake-2"]
    assert all(message["pressed"] is True for message in brain.messages("wake"))
    brain.say("stop_listening", recording="wake-2")


def test_a_second_press_ends_the_recording(brain, make):
    made = pressable(brain, make)
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    made._pressed()

    assert wait_for(lambda: brain.messages("audio_end"))
    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "pressed"}]
    # Told after every piece of audio, and no more comes.
    assert brain.kinds()[-1] == "audio_end"
    time.sleep(0.1)
    assert brain.kinds()[-1] == "audio_end"
    assert brain.messages("wake") != [] and len(brain.messages("wake")) == 1
    # The brain can't be waiting on audio which isn't coming: it's over until the next press.
    assert wait_for(lambda: made._recording is None)
    made._pressed()
    assert wait_for(lambda: len(brain.messages("wake")) == 2)
    brain.say("stop_listening")


def test_a_press_ends_the_answer_to_a_question_too(brain, make):
    made = pressable(brain, make)
    brain.say("listen", recording="listen-1")
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    made._pressed()

    assert wait_for(lambda: brain.messages("audio_end"))
    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "pressed"}]
    # Not a recording of its own.
    assert brain.messages("wake") == []


def test_a_reply_which_starts_while_a_press_is_listening_isnt_played(brain, make):
    # Pressed while the brain is still working on the last request: its reply would play
    # into the open microphone, which on a push-to-talk satellite has no echo cancelling,
    # and be heard as the user's next request. So it's stopped as it starts, as a press
    # over it would have done.
    made = pressable(brain, make)
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 1)
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=0.8, kind="reply", paused=False)
    brain.say("stream_audio", np.array([1, 2, 3], np.int16).tobytes(), id="reply-1")

    assert wait_for(lambda: brain.messages("played"))
    (reply,) = made.speaker.streams()
    assert reply.stopped
    assert brain.messages("played")[0]["id"] == "reply-1" and brain.messages("played")[0]["stopped"]
    # Still listening to the user.
    count = len(brain.recordings())
    assert wait_for(lambda: len(brain.recordings()) > count)
    brain.say("stop_listening")


def test_a_reply_sound_while_a_press_is_listening_isnt_played_either(brain, make):
    made = pressable(brain, make)
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 1)
    brain.say("play_sound", id="sound-1", name="not_heard.wav", volume=1.0, kind="reply")

    assert wait_for(lambda: brain.messages("played"))
    (played,) = brain.messages("played")
    assert played["id"] == "sound-1" and played["stopped"]
    brain.say("stop_listening")


def test_the_chime_for_an_answer_the_brain_asked_for_still_plays(brain, make):
    # Only what a press started stops a reply: the brain's own listen, for the answer to a
    # question it asked, keeps its chime, the user's cue that Nova is waiting.
    made = pressable(brain, make)
    brain.say("listen", recording="listen-1")
    assert wait_for(lambda: len(brain.recordings()) >= 1)
    brain.say("play_sound", id="chime-1", name="listening.wav", volume=0.4, kind="reply")

    assert wait_for(lambda: made.speaker.files())
    (chime,) = [playback for playback in made.speaker.playing if playback.filename]
    assert not chime.stopped
    chime.finish()
    assert wait_for(lambda: brain.messages("played"))
    assert not brain.messages("played")[0]["stopped"]
    brain.say("stop_listening", recording="listen-1")


def test_after_the_press_s_recording_ends_a_reply_plays(brain, make):
    made = pressable(brain, make)
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 1)
    brain.say("stop_listening")
    assert wait_for(lambda: brain.messages("audio_end") or made._recording is None)
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=0.8, kind="reply", paused=False)
    brain.say("stream_audio", np.array([1, 2, 3], np.int16).tobytes(), id="reply-1")

    assert wait_for(lambda: made.speaker.streams() and made.speaker.streams()[0].pieces)
    assert not made.speaker.streams()[0].stopped


def test_a_wake_word_satellite_plays_a_reply_over_its_recording_as_before(brain, make):
    # The Pi cancels its own echo, so a reply which starts while it listens plays as it always has.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=0.8, kind="reply", paused=False)
    brain.say("stream_audio", np.array([1, 2, 3], np.int16).tobytes(), id="reply-1")

    assert wait_for(lambda: made.speaker.streams() and made.speaker.streams()[0].pieces)
    assert not made.speaker.streams()[0].stopped
    brain.say("stop_listening")


def test_a_press_over_a_reply_stops_it_and_listens(brain, make):
    made = pressable(brain, make)
    brain.say("play_stream", id="music-1", rate=44100, channels=2, volume=0.5, kind="music", paused=False)
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=0.8, kind="reply", paused=False)
    brain.say("stream_audio", np.array([1, 2, 3], np.int16).tobytes(), id="reply-1")
    assert wait_for(lambda: len(made.speaker.streams()) == 2 and made.speaker.streams()[1].pieces)
    music, reply = made.speaker.streams()
    made._pressed()

    assert wait_for(lambda: brain.messages("played"))
    assert reply.stopped
    assert music.paused and not music.done
    assert brain.messages("wake") == [{"type": "wake", "talked_over": True, "pre_roll": 0, "recording": "wake-1",
                                       "pressed": True}]
    # Told of the press before the end of the reply it stopped, as for the wake word.
    assert brain.kinds().index("wake") < brain.kinds().index("played")
    # Heard to be listening, though the reply was stopped: the sound isn't stopped with it.
    listening = os.path.join(made.sounds_folder, "listening.wav")
    assert made.speaker.files() == [listening]
    assert not made.speaker.playing[-1].stopped
    brain.say("stop_listening")


def test_a_press_while_muted_still_listens(brain, make):
    made = pressable(brain, make)
    brain.say("state", volumes={}, muted=True)
    assert wait_for(lambda: made.state.muted is True)
    made._pressed()

    assert wait_for(lambda: len(brain.recordings()) >= 1)
    assert brain.messages("wake")[0]["pressed"] is True
    brain.say("stop_listening")


# A microphone which gives nothing: unplugged, switched off, or the wrong one chosen.

SILENT_SAID = [{"type": "say", "what": "mic_silent"}]


@pytest.fixture
def soon_given_up(monkeypatch):
    """Has a recording whose microphone gives nothing given up after a fifth of a second, not three."""
    monkeypatch.setattr(satellite, "NO_AUDIO_SECONDS", 0.2)


def test_a_recording_whose_microphone_gives_nothing_is_given_up_and_nova_says_so(brain, make, soon_given_up, caplog):
    # It never ended: the listening sound, and then nothing, with the satellite stuck in the read.
    made = tray_pressable(brain, make)
    made.microphone.die()
    with caplog.at_level(logging.WARNING):
        made._pressed()
        assert wait_for(lambda: brain.messages("say") == SILENT_SAID)
    assert wait_for(lambda: made._recording is None and made.microphone.holds == 0)
    # The brain is told the recording is over, in the word it already has for one given up.
    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "cancelled"}]
    assert brain.recordings() == []
    assert brain.messages("microphone") == [{"type": "microphone", "problem": "mic_silent"}]
    assert made._app_state().reason == "mic_silent" and made.tray.changes
    assert caplog.text.count("The microphone gave nothing for 0 seconds, so the recording was given up") == 1
    assert made._busy() is None

    # Plugged back in: the next press is heard, and nothing is wrong any more.
    made.microphone.revive()
    made._pressed()
    assert wait_for(lambda: brain.recordings())
    assert wait_for(lambda: brain.messages("microphone")[-1] == {"type": "microphone", "problem": None})
    assert made._app_state().reason != "mic_silent"
    assert brain.messages("say") == SILENT_SAID
    brain.say("stop_listening")


def test_a_recording_the_brain_stopped_for_want_of_audio_is_still_said_to_have_had_none(brain, make, soon_given_up):
    # The brain gives up on a recording with no audio after two seconds, a second before the
    # satellite does: ended there as an ordinary stop, nothing would have been said.
    made = pressable(brain, make)
    made.microphone.die()
    made._pressed()
    assert wait_for(lambda: brain.messages("wake"))
    brain.say("stop_listening")
    brain.say("allow", kind="reply")
    assert wait_for(lambda: brain.messages("say") == SILENT_SAID)
    assert wait_for(lambda: made._recording is None)
    # The brain has ended it already, and may be listening to something new by now.
    assert brain.messages("audio_end") == []


def test_a_wake_word_satellites_microphone_dying_part_way_ends_the_recording(brain, make, soon_given_up):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    made.microphone.die()
    assert wait_for(lambda: brain.messages("say") == SILENT_SAID)
    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "cancelled"}]
    assert wait_for(lambda: made._recording is None)
    made.microphone.revive()


def test_an_answer_the_brain_asks_to_hear_is_told_once_while_the_microphone_goes_on_giving_nothing(brain, make,
                                                                                                    soon_given_up):
    # A conversation listens again as soon as a turn ends: every few seconds, for as long as it lasts.
    made = pressable(brain, make)
    made.microphone.die()
    for number in (1, 2, 3):
        brain.say("listen", recording=f"listen-{number}")
        assert wait_for(lambda: len(brain.messages("audio_end")) == number)
        assert wait_for(lambda: made._recording is None)
    assert brain.messages("say") == SILENT_SAID
    assert brain.messages("microphone") == [{"type": "microphone", "problem": "mic_silent"}]
    # A press is his own, and is told each time.
    made._pressed()
    assert wait_for(lambda: brain.messages("say") == SILENT_SAID * 2)


@pytest.mark.parametrize("ends, code", [(lambda made, brain: made._menu_chosen("quit"), satellite.QUIT_CODE),
                                        (lambda made, brain: made._menu_chosen("restart"), satellite.RESTART_CODE),
                                        (lambda made, brain: brain.say("restart"), 1)])
def test_quit_restart_and_the_brains_restart_end_a_satellite_whose_microphone_gives_nothing(brain, make, ends, code):
    # Each took the icon away and left the satellite running, holding its port, for good.
    made = tray_pressable(brain, make)
    made.microphone.die()
    made._pressed()
    assert wait_for(lambda: brain.messages("wake") and made._recording is not None)
    ends(made, brain)
    assert wait_for(lambda: made.exited)
    assert made.exited == [code]
    # Given up on as the satellite stops, and not said to be a dead microphone: nobody waited to see.
    assert brain.messages("say") == [] and made.microphone.holds == 0


def test_a_second_press_ends_a_recording_whose_microphone_gives_nothing(brain, make):
    # It only set the recording's end, which the stuck read never looked at.
    made = pressable(brain, make)
    made.microphone.die()
    made._pressed()
    assert wait_for(lambda: brain.messages("wake") and made._recording is not None)
    made._pressed()
    assert wait_for(lambda: brain.messages("audio_end") == [{"type": "audio_end", "reason": "pressed"}])
    assert wait_for(lambda: made._recording is None)
    assert brain.messages("say") == []


def test_a_recording_given_up_for_no_audio_takes_the_orb_off_listening(brain, make, pc, orbs, soon_given_up):
    made = pressable(brain, make)
    made.microphone.die()
    made._pressed()
    assert wait_for(lambda: brain.messages("say") == SILENT_SAID)
    assert wait_for(lambda: made.orb.shown == ["listening", "hidden"])


def test_a_recording_the_computer_slept_through_isnt_told_as_a_microphone_giving_nothing(brain, make, asleep,
                                                                                         soon_given_up, tmp_path):
    # A lid shut part way through a recording: opened hours later, Nova would have said the
    # microphone gave no sound, aloud, to a room which asked nothing.
    made = pressable(brain, make)
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    made.microphone.die()
    asleep(600)
    assert wait_for(lambda: made._recording is None)
    assert wait_for(lambda: saved_whole(tmp_path / "latency.jsonl"))
    assert latency_lines(tmp_path)[-1]["outcome"] == "slept"
    assert brain.messages("say") == [] and made._mic_problem() is None
    assert PHRASE not in made.speaker.files()


def test_a_press_with_no_brain_gets_the_phrase(brain, make):
    brain.up = False
    made = make(satellite={"trigger": "push_to_talk"})
    made._pressed()

    assert wait_for(lambda: PHRASE in made.speaker.files())
    # Only the phrase: no sound for a recording which wasn't made.
    assert made.speaker.files() == [PHRASE]
    # Not stuck: it's waiting for the next press, which gets the phrase again.
    assert wait_for(lambda: made._recording is None and not made._press_pending)
    made.speaker.playing.clear()
    made._pressed()
    assert wait_for(lambda: PHRASE in made.speaker.files())


@pytest.fixture
def asleep(monkeypatch):
    """
    Puts the computer to sleep for so many seconds, as the link's two clocks show it: the one
    which counts time asleep runs on, and the steady one stops, as on a Mac. Awake, both keep
    real time.
    """
    ahead = [0.0]
    # Not raising: a link from before it looked for sleep has no such clock, and sleeps on.
    monkeypatch.setattr(satellite_link, "_through_sleep", lambda: time.time() + ahead[0], raising=False)

    def asleep(seconds):
        ahead[0] += seconds

    return asleep


def test_a_press_just_after_the_computer_woke_waits_for_the_brain(brain, make, asleep):
    # Opening the lid to ask something: the connection it slept with is dead and the new one
    # a few seconds coming, and the press got "I can't reach the server" with the brain fine.
    made = pressable(brain, make)
    # Asleep for ten minutes, the brain let its connection go long ago, and the network isn't back yet.
    brain.up = False
    asleep(600)
    brain.sockets[-1].shutdown(socket.SHUT_RDWR)
    made._pressed()
    time.sleep(0.3)
    assert PHRASE not in made.speaker.files()
    assert brain.messages("wake") == []

    brain.up = True
    assert wait_for(lambda: brain.messages("wake"))
    assert brain.messages("wake")[0]["pressed"] is True
    assert wait_for(lambda: len(brain.recordings()) >= 1)
    assert PHRASE not in made.speaker.files()
    brain.say("stop_listening")


def test_a_press_whose_first_tries_fail_is_answered_by_a_brain_back_inside_its_wait(brain, make, asleep, monkeypatch):
    # The network is seldom back the moment a lid opens. The press hurried the first try
    # only, and each one which failed after it was waited twice as long for: a brain back
    # in the sixth second wasn't tried until the fourteenth, and the press, which waits
    # ten, was told it couldn't be reached.
    monkeypatch.setattr(satellite_link, "RETRY_FIRST", 0.1)
    monkeypatch.setattr(satellite_link, "RETRY_LONGEST", 30)
    monkeypatch.setattr(satellite, "PRESS_HOLDS", 5)
    made = pressable(brain, make)
    tries = []

    def back_at_the_ninth_try(address, timeout=None):
        # Counted in tries, not seconds: at a tenth of a second apart the ninth comes within
        # one, and doubling each time it would come after twenty-five.
        tries.append(address)
        if len(tries) < 9:
            raise ConnectionRefusedError("The network isn't back")
        return brain.connect(address, timeout)

    monkeypatch.setattr(satellite_link.socket, "create_connection", back_at_the_ninth_try)
    asleep(600)
    brain.sockets[-1].shutdown(socket.SHUT_RDWR)
    made._pressed()
    assert wait_for(lambda: brain.messages("wake") or PHRASE in made.speaker.files(), seconds=8)
    assert PHRASE not in made.speaker.files()
    assert brain.messages("wake")[0]["pressed"] is True
    brain.say("stop_listening")


def test_a_press_inside_the_links_wait_after_a_sleep_has_the_brain_tried_at_once(brain, make, asleep, monkeypatch):
    # The link lets the first seconds after a sleep go by before it tries the brain, for the
    # wakes a computer makes by itself. A press is somebody there.
    monkeypatch.setattr(satellite_link, "WAKE_SETTLE", 30)
    made = pressable(brain, make)
    asleep(600)
    assert wait_for(lambda: not connected(made))
    time.sleep(0.3)
    assert len(brain.hellos) == 1
    made._pressed()
    assert wait_for(lambda: brain.messages("wake"), seconds=3)
    assert len(brain.hellos) == 2
    assert PHRASE not in made.speaker.files()
    brain.say("stop_listening")


def test_a_media_button_inside_the_links_wait_after_a_sleep_has_the_brain_tried_at_once(brain, make, windows, asleep,
                                                                                         monkeypatch):
    # It does nothing itself, with no brain to pass it to, but the next one finds the brain.
    monkeypatch.setattr(satellite_link, "WAKE_SETTLE", 30)
    made = pressable(brain, make)
    asleep(600)
    assert wait_for(lambda: not connected(made))
    time.sleep(0.3)
    assert len(brain.hellos) == 1
    made.media.on_button("pause")
    assert wait_for(lambda: len(brain.hellos) == 2 and connected(made), seconds=3)


def test_a_press_just_after_the_computer_woke_waits_only_so_long(brain, make, asleep, monkeypatch):
    # Long enough that a slow moment between the press and the look below isn't taken for the wait being over.
    monkeypatch.setattr(satellite, "PRESS_HOLDS", 1.5)
    made = pressable(brain, make)
    brain.up = False
    asleep(600)
    brain.sockets[-1].shutdown(socket.SHUT_RDWR)
    made._pressed()
    time.sleep(0.2)
    assert PHRASE not in made.speaker.files()
    # No brain by then, so it's said as it always is.
    assert wait_for(lambda: PHRASE in made.speaker.files())
    assert brain.messages("wake") == []


def test_a_press_just_after_the_computer_woke_still_dismisses_at_once(brain, make, asleep, tmp_path):
    # What rings while the brain is away is stopped by the press alone, which waits for nobody.
    brain.up = False
    AlarmCopy(str(tmp_path / "alarm_copy.json")).replace([entry(time.time() - 1)])
    made = make(satellite={"trigger": "push_to_talk"})
    assert wait_for(lambda: made.ringer.ringing)
    asleep(600)
    made._pressed()
    assert wait_for(lambda: not made.ringer.ringing, seconds=2)
    assert PHRASE not in made.speaker.files()


def test_a_turn_the_computer_slept_through_ends_without_a_word(brain, make, asleep, tmp_path, caplog):
    # The lid shut while Nova was answering: opened hours later, perhaps somewhere else, the
    # computer said "I can't reach the server" aloud to a room which had asked nothing.
    made = pressable(brain, make)
    forgotten = noting_when_the_brain_is_forgotten(made)
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")
    assert wait_for(lambda: made._recording is None)
    with caplog.at_level(logging.INFO, logger="satellite"):
        asleep(600)
        brain.drop()
        assert forgotten.wait(5)
        time.sleep(0.2)
    assert PHRASE not in made.speaker.files()
    # What rings by itself may ring again, as after the phrase.
    assert "announcement" not in made.speaker.silenced
    assert latency_lines(tmp_path)[-1]["outcome"] == "slept"
    assert "Saying the brain can't be reached" not in caplog.text


def test_a_recording_the_computer_slept_through_ends_without_a_word(brain, make, asleep, tmp_path):
    made = pressable(brain, make)
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    asleep(600)
    brain.drop()
    assert wait_for(lambda: made._recording is None)
    assert wait_for(lambda: saved_whole(tmp_path / "latency.jsonl"))
    time.sleep(0.2)
    assert PHRASE not in made.speaker.files()
    assert latency_lines(tmp_path)[-1]["outcome"] == "slept"


def test_a_recording_the_computer_slept_through_is_no_warning(brain, make, asleep, caplog):
    # A sleep is not a fault, and a laptop's log was a wall of warnings for them.
    made = pressable(brain, make)
    # Far longer than the test, so the recording can't end at its limit before the sleep, however slow the run.
    made.longest_request = 600
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    with caplog.at_level(logging.INFO):
        asleep(600)
        brain.drop()
        assert wait_for(lambda: made._recording is None)
        time.sleep(0.2)
    assert [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING] == []
    assert "Lost the brain part way through a recording" in caplog.text


def test_an_answer_the_computer_slept_through_ends_without_a_word(brain, make, asleep):
    made = make()
    forgotten = noting_when_the_brain_is_forgotten(made)
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")
    assert wait_for(lambda: made.wake.listening)
    # A question, and the answer to it on its way.
    sent = len(brain.recordings())
    brain.say("listen")
    assert wait_for(lambda: len(brain.recordings()) >= sent + 2)
    asleep(600)
    brain.drop()

    assert forgotten.wait(5)
    assert wait_for(lambda: made.wake.listening)
    time.sleep(0.2)
    assert PHRASE not in made.speaker.files()


def test_the_log_says_each_time_the_phrase_is_played(brain, make, caplog):
    # So how often a satellite says it can't reach the brain can be counted.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    with caplog.at_level(logging.INFO, logger="satellite"):
        made.wake.say()
        assert wait_for(lambda: len(brain.recordings()) >= 2)
        brain.say("stop_listening")
        assert wait_for(lambda: made.wake.listening)
        brain.drop()
        assert wait_for(lambda: PHRASE in made.speaker.files())
    said = [record for record in caplog.records if record.getMessage() == "Saying the brain can't be reached"]
    assert len(said) == 1 and said[0].levelno == logging.INFO


def test_losing_the_brain_during_a_pressed_recording_says_the_phrase(brain, make):
    made = pressable(brain, make)
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.drop()

    assert wait_for(lambda: PHRASE in made.speaker.files())
    assert wait_for(lambda: made._recording is None)


def test_a_press_while_the_fallback_rings_dismisses_it(brain, make, tmp_path):
    brain.up = False
    AlarmCopy(str(tmp_path / "alarm_copy.json")).replace([entry(time.time() - 1)])
    made = make(satellite={"trigger": "push_to_talk"})
    alarm = os.path.join(paths.SOUNDS_DIR, "alarm_sound.wav")
    assert wait_for(lambda: alarm in made.speaker.files())
    assert made.ringer.ringing
    made._pressed()

    assert wait_for(lambda: not made.ringer.ringing)
    # The ringer stops its rings and only then has the copy record them as dismissed, so the record is waited for.
    assert wait_for(lambda: made.alarms.away_report() == {"rang": ["alarm-1@1729587600"],
                                                          "dismissed": ["alarm-1@1729587600"]})
    # Dismissing is all it does, as for the wake word: no recording, no sound, no phrase.
    assert wait_for(lambda: "announcement" not in made.speaker.silenced)
    assert made.speaker.files() == [alarm]
    assert PHRASE not in made.speaker.files()


def test_push_to_talk_opens_the_microphone_only_while_recording(brain, make):
    # So the PC can sleep, and its microphone light is only on while it listens.
    made = pressable(brain, make)
    assert made.microphone.always_open is False and made.speaker.always_open is False
    assert made.microphone.holds == 0

    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    assert made.microphone.holds == 1
    brain.say("stop_listening")
    assert wait_for(lambda: made.microphone.holds == 0)

    # And for the answer to a question.
    before = len(brain.recordings())
    brain.say("listen", recording="listen-1")
    assert wait_for(lambda: made.microphone.holds == 1)
    assert wait_for(lambda: len(brain.recordings()) >= before + 2)
    brain.say("stop_listening", recording="listen-1")
    assert wait_for(lambda: made.microphone.holds == 0)
    assert made.microphone.unheld_reads == 0

    # The Pi's are open throughout, as they always were.
    wake_word = make()
    assert wake_word.microphone.always_open is True and wake_word.speaker.always_open is True


def test_a_push_to_talk_satellite_tells_the_watchdog_while_it_waits(brain, make, monkeypatch):
    # Its microphone is closed while it waits, so nothing else would - and systemd
    # restarts a satellite which hasn't for 150 seconds.
    monkeypatch.setattr(satellite, "PRESS_WAIT", 0.02)
    beats = []
    monkeypatch.setattr(satellite.watchdog, "beat", lambda at=None: beats.append(at))
    pressable(brain, make)
    assert wait_for(lambda: len(beats) >= 5)


def test_a_press_wakes_the_wait_at_once(brain, make, monkeypatch):
    # Not left until the next look, a second on.
    monkeypatch.setattr(satellite, "PRESS_WAIT", 30)
    made = pressable(brain, make)
    time.sleep(0.1)
    made._pressed()
    assert wait_for(lambda: brain.messages("wake"), seconds=2)
    brain.say("stop_listening")


def test_the_listener_is_made_only_for_a_push_to_talk_satellite_and_closed_with_it(brain, make):
    made = pressable(brain, make)
    assert wait_for(lambda: made.press_listener is not None and made.press_listener.started)
    assert made.press_listener.port == 10401
    assert made.press_listener.on_press == made._pressed
    # What a second launch of the app asks for: the settings page.
    assert made.press_listener.on_open == made._open_page
    listener = made.press_listener
    made.stop()
    assert wait_for(lambda: made.exited)
    assert listener.closed

    wake_word = make()
    assert wait_for(lambda: connected(wake_word))
    assert wake_word.press_listener is None


def test_the_running_mark_says_the_press_port(brain, make, tmp_path):
    # So a second launcher can find the running one and ask it to open its page.
    made = pressable(brain, make)
    mark = json.loads((tmp_path / "running").read_text())
    assert mark["press_port"] == made.press_listener.port == 10401
    assert isinstance(mark["started_at"], float)


def test_on_a_pc_the_listener_can_be_asked_to_end_nova_with_the_key_in_the_running_mark(brain, make, tmp_path,
                                                                                         monkeypatch):
    # The key an update's or a deploy's stop reads, from a file only this account can read.
    monkeypatch.setattr(satellite, "_on_windows", lambda: True)
    made = pressable(brain, make)
    assert made.press_listener.on_quit == made._end_as_asked
    # And Nova's removal from the PC asks the same way, for an end which is his Quit.
    assert made.press_listener.on_removal == made._end_for_removal
    mark = json.loads((tmp_path / "running").read_text())
    assert mark["quit_key"] == made.press_listener.quit_key == "k" * 64


def test_elsewhere_the_listener_cant_be_asked_to_end_nova(brain, make, tmp_path, monkeypatch):
    # A Mac's update and deploy stop Nova with a signal, which it ends cleanly on: no need, so no way in.
    monkeypatch.setattr(satellite, "_on_windows", lambda: False)
    made = pressable(brain, make)
    assert made.press_listener.on_quit is None and made.press_listener.on_removal is None
    assert "quit_key" not in json.loads((tmp_path / "running").read_text())


def test_a_wake_word_satellites_mark_has_no_port(brain, make, tmp_path):
    made = make()
    assert wait_for(lambda: connected(made))
    mark = json.loads((tmp_path / "running").read_text())
    assert "press_port" not in mark and "started_at" in mark


def test_a_satellite_which_cant_have_its_press_port_stops_before_reaching_the_brain(brain, make, monkeypatch):
    # Bound before the link, so one which can't listen for presses is started again by
    # the launcher without the brain hearing of it each time.
    class Taken(FakePress):
        def start(self):
            raise OSError("Address already in use")

    monkeypatch.setattr(satellite, "PressListener", Taken)
    made = make(start=False, satellite={"trigger": "push_to_talk"})
    with pytest.raises(OSError):
        made.run()
    assert made.link is None and brain.sockets == []


def test_a_press_through_the_real_listener_starts_a_recording(brain, make, monkeypatch):
    # Port 0, as the setting can't be, so the test takes whichever port is free.
    monkeypatch.setattr(satellite, "PressListener",
                        lambda port, on_press, on_open=None, on_quit=None, on_removal=None:
                        PressListener(0, on_press, on_open, on_quit, on_removal))
    made = pressable(brain, make)
    assert wait_for(lambda: made.press_listener is not None and made.press_listener.port)
    port = made.press_listener.port
    # A plain socket, as the fake brain stands in for socket.create_connection.
    with socket.socket() as sock:
        sock.settimeout(5)
        sock.connect(("127.0.0.1", port))
        sock.sendall(f"POST /press HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-Nova-Press: 1\r\n"
                     f"Content-Length: 0\r\n\r\n".encode())
        assert sock.recv(100).startswith(b"HTTP/1.0 204")

    assert wait_for(lambda: len(brain.recordings()) >= 1)
    assert brain.messages("wake")[0]["pressed"] is True
    brain.say("stop_listening")


def test_a_push_to_talk_satellite_stops_when_asked(brain, make):
    made = make(satellite={"trigger": "push_to_talk"})
    assert made.wake is None
    assert wait_for(lambda: connected(made))
    made.stop()
    assert wait_for(lambda: made.exited)


def test_wake_word_satellite_hello_is_unchanged(brain, make):
    make()
    assert wait_for(lambda: brain.hellos)
    assert brain.hellos[0]["push_to_talk"] is False


# The machine, and notes saved in its Downloads folder

@pytest.fixture
def downloads(tmp_path, monkeypatch):
    """A PC with a Downloads folder of its own, which notes are saved in."""
    folder = tmp_path / "Downloads"
    folder.mkdir()
    monkeypatch.setattr(satellite, "machine_kind", lambda: "pc")
    monkeypatch.setattr(satellite, "downloads_folder", lambda: str(folder))
    return folder


def note_answers(brain):
    return brain.messages("note_saved")


def test_hello_carries_machine_and_notes(brain, make, downloads):
    make()
    assert wait_for(lambda: brain.hellos)
    assert brain.hellos[0]["machine"] == "pc" and brain.hellos[0]["saves_notes"] is True


def test_hello_says_no_notes_where_there_is_no_downloads_folder(brain, make, monkeypatch):
    # The Pi: it says what it is, and has no notes tool.
    monkeypatch.setattr(satellite, "machine_kind", lambda: "pi")
    monkeypatch.setattr(satellite, "downloads_folder", lambda: None)
    make()
    assert wait_for(lambda: brain.hellos)
    assert brain.hellos[0]["machine"] == "pi" and brain.hellos[0]["saves_notes"] is False


def test_a_downloads_lookup_which_fails_gives_a_hello_which_saves_no_notes(brain, make, monkeypatch, caplog):
    # The Windows lookup has never run on real Windows: whatever it raises, the satellite
    # still starts and connects, and says it doesn't save notes.
    def fails():
        raise ValueError("Windows said something odd")

    monkeypatch.setattr(satellite, "machine_kind", lambda: "pc")
    monkeypatch.setattr(satellite, "downloads_folder", fails)
    with caplog.at_level(logging.WARNING):
        make()
        assert wait_for(lambda: brain.hellos)
    assert brain.hellos[0]["machine"] == "pc" and brain.hellos[0]["saves_notes"] is False
    assert caplog.text.count("Windows said something odd") == 1


def test_a_machine_which_cant_be_told_is_unknown_not_a_stopped_satellite(brain, make, monkeypatch, caplog):
    def fails():
        raise OSError("no such thing")

    monkeypatch.setattr(satellite, "machine_kind", fails)
    monkeypatch.setattr(satellite, "downloads_folder", fails)
    with caplog.at_level(logging.WARNING):
        made = make()
        assert wait_for(lambda: connected(made))
    assert brain.hellos[0]["machine"] is None and brain.hellos[0]["saves_notes"] is False


def test_save_note_writes_and_answers(brain, make, downloads):
    made = make()
    assert wait_for(lambda: connected(made))

    brain.say("save_note", "Bins: green on Tuesday\nblue on Friday".encode(), id="note-7", title="Bins")

    assert wait_for(lambda: note_answers(brain))
    assert note_answers(brain) == [{"type": "note_saved", "id": "note-7", "file": "Bins.txt"}]
    assert (downloads / "Bins.txt").read_bytes() == b"Bins: green on Tuesday\nblue on Friday"


def test_a_taken_name_is_numbered_not_overwritten(brain, make, downloads):
    (downloads / "Bins.txt").write_text("mine")
    made = make()
    assert wait_for(lambda: connected(made))

    brain.say("save_note", b"new", id="note-1", title="Bins")

    assert wait_for(lambda: note_answers(brain))
    assert note_answers(brain)[0]["file"] == "Bins (2).txt"
    assert (downloads / "Bins.txt").read_text() == "mine"


def test_the_longest_note_arrives_whole(brain, make, downloads):
    made = make()
    assert wait_for(lambda: connected(made))
    # 50,000 characters of two and three bytes each: far more than a line of JSON may hold.
    text = "\u00e9\u4e2d" * 25_000

    brain.say("save_note", text.encode(), id="note-1", title="Long")

    assert wait_for(lambda: note_answers(brain))
    assert note_answers(brain)[0]["file"] == "Long.txt"
    # Compared first: pytest would otherwise work out how 50,000 characters differ, which can run for hours.
    same = (downloads / "Long.txt").read_bytes().decode() == text
    assert same


def test_save_note_ends_lines_as_the_machine_does(brain, make, downloads, monkeypatch):
    # Windows' Notepad wants \r\n. Only the satellite's own sys is changed, so nothing else notices.
    monkeypatch.setattr(satellite, "sys", types.SimpleNamespace(platform="win32"))
    made = make()
    assert wait_for(lambda: connected(made))

    brain.say("save_note", b"one\ntwo", id="note-1", title="Lines")

    assert wait_for(lambda: note_answers(brain))
    assert (downloads / "Lines.txt").read_bytes() == b"one\r\ntwo"


def test_save_note_refusal_is_answered(brain, make, downloads, monkeypatch):
    def refuse(folder, title, text, windows):
        raise NoteRefused("That note's too long to save.")

    monkeypatch.setattr(satellite, "save_note", refuse)
    made = make()
    assert wait_for(lambda: connected(made))

    brain.say("save_note", b"x", id="note-1", title="Bins")

    assert wait_for(lambda: note_answers(brain))
    assert note_answers(brain) == [{"type": "note_saved", "id": "note-1", "error": "That note's too long to save."}]


def test_save_note_without_downloads_answers_an_error(brain, make, monkeypatch):
    monkeypatch.setattr(satellite, "machine_kind", lambda: "pi")
    monkeypatch.setattr(satellite, "downloads_folder", lambda: None)
    made = make()
    assert wait_for(lambda: connected(made))

    brain.say("save_note", b"x", id="note-1", title="Bins")

    assert wait_for(lambda: note_answers(brain))
    assert note_answers(brain) == [{"type": "note_saved", "id": "note-1",
                                    "error": "There's no Downloads folder to save it in."}]


def test_save_note_looks_for_the_folder_when_asked_not_when_it_started(brain, make, tmp_path, monkeypatch):
    # It was there for the hello, and has been moved since - or wasn't, and has been made.
    folder = {"now": str(tmp_path)}
    monkeypatch.setattr(satellite, "machine_kind", lambda: "pc")
    monkeypatch.setattr(satellite, "downloads_folder", lambda: folder["now"])
    made = make()
    assert wait_for(lambda: connected(made))
    assert brain.hellos[0]["saves_notes"] is True

    folder["now"] = None
    brain.say("save_note", b"x", id="note-1", title="Gone")
    assert wait_for(lambda: len(note_answers(brain)) == 1)
    assert note_answers(brain)[0]["error"] == "There's no Downloads folder to save it in."
    assert not (tmp_path / "Gone.txt").exists()

    folder["now"] = str(tmp_path)
    brain.say("save_note", b"x", id="note-2", title="Back")
    assert wait_for(lambda: len(note_answers(brain)) == 2)
    assert note_answers(brain)[1] == {"type": "note_saved", "id": "note-2", "file": "Back.txt"}


def test_a_downloads_lookup_which_fails_when_a_note_comes_is_answered(brain, make, downloads, monkeypatch):
    def fails():
        raise OSError("Windows said something odd")

    made = make()
    assert wait_for(lambda: connected(made))
    monkeypatch.setattr(satellite, "downloads_folder", fails)

    brain.say("save_note", b"x", id="note-1", title="Bins")

    assert wait_for(lambda: note_answers(brain))
    assert note_answers(brain) == [{"type": "note_saved", "id": "note-1",
                                    "error": "There's no Downloads folder to save it in."}]


def test_a_note_which_fails_unexpectedly_is_answered(brain, make, downloads, monkeypatch):
    def fails(folder, title, text, windows):
        raise RuntimeError("something nobody planned for")

    monkeypatch.setattr(satellite, "save_note", fails)
    made = make()
    assert wait_for(lambda: connected(made))

    brain.say("save_note", b"x", id="note-1", title="Bins")

    assert wait_for(lambda: note_answers(brain))
    assert note_answers(brain) == [{"type": "note_saved", "id": "note-1", "error": "The file couldn't be written."}]


def test_a_note_which_isnt_text_is_answered(brain, make, downloads):
    made = make()
    assert wait_for(lambda: connected(made))

    brain.say("save_note", b"\xff\xfe", id="note-1", title="Bins")

    assert wait_for(lambda: note_answers(brain))
    assert note_answers(brain) == [{"type": "note_saved", "id": "note-1", "error": "The file couldn't be written."}]
    assert list(downloads.iterdir()) == []


def test_a_note_without_an_id_is_dropped_and_the_satellite_goes_on(brain, make, downloads, caplog):
    made = make()
    assert wait_for(lambda: connected(made))

    with caplog.at_level(logging.WARNING):
        brain.say("save_note", b"x", title="Bins")
        brain.say("save_note", b"y", id="note-2", title="Next")
        assert wait_for(lambda: note_answers(brain))
    # Nobody could be told, so nothing was written for the first - and the next is saved.
    assert note_answers(brain) == [{"type": "note_saved", "id": "note-2", "file": "Next.txt"}]
    assert not (downloads / "Bins.txt").exists()
    assert "without an id" in caplog.text


def test_save_note_is_done_off_the_links_own_thread(brain, make, downloads, monkeypatch):
    # The link's reader is what hears the brain, and answers its pings: it never waits on the disk.
    ran_on = []

    def save(folder, title, text, windows):
        ran_on.append(threading.current_thread().name)
        return "Bins.txt"

    monkeypatch.setattr(satellite, "save_note", save)
    made = make()
    assert wait_for(lambda: connected(made))

    brain.say("save_note", b"x", id="note-1", title="Bins")

    assert wait_for(lambda: note_answers(brain))
    assert ran_on and ran_on[0] != "satellite-link"


@pytest.mark.parametrize("how", ["saves", "refuses", "fails"])
def test_save_note_never_logs_the_text(brain, make, downloads, monkeypatch, caplog, how):
    secret = "my-bank-pin-is-4921"
    if how == "refuses":
        def save(folder, title, text, windows):
            raise NoteRefused("That note's too long to save.")

        monkeypatch.setattr(satellite, "save_note", save)
    elif how == "fails":
        def save(folder, title, text, windows):
            # As an exception can, by carrying what it was handed.
            raise RuntimeError(f"couldn't write {text}")

        monkeypatch.setattr(satellite, "save_note", save)
    made = make()
    # Each wait as long as a busy machine can need, and each assert saying which it is, so a failure
    # names itself: only the one about the log is about the note's text.
    assert wait_for(lambda: connected(made), seconds=15), "the satellite never connected"

    with caplog.at_level(logging.DEBUG):
        brain.say("save_note", secret.encode(), id="note-1", title="Pin")
        assert wait_for(lambda: note_answers(brain), seconds=15), "the satellite never answered the note"
        # The answer is logged just after it's sent.
        time.sleep(0.1)

    assert secret not in caplog.text, "the note's text is in the log"
    if how == "saves":
        assert "Saved a note as Pin.txt" in caplog.text, "the saved note's file isn't in the log"


def quiet_until_said(brain, made, on):
    brain.say("quiet", on=on)
    if on:
        assert wait_for(lambda: made._quiet_until > time.monotonic())


def test_the_wake_word_is_ignored_while_nova_speaks_on_another_satellite(brain, make):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    brain.say("play_stream", id="music-1", rate=44100, channels=2, volume=0.5, kind="music", paused=False)
    assert wait_for(lambda: made.speaker.streams())
    quiet_until_said(brain, made, True)
    made.wake.say()
    # Heard, and let go: no wake for the brain, and nothing here stopped or paused.
    assert wait_for(lambda: made.wake.listening)
    time.sleep(0.2)
    assert brain.messages("wake") == []
    assert not made.speaker.streams()[0].paused


def test_the_wake_word_works_again_just_after_the_other_satellite_stops(brain, make, monkeypatch):
    monkeypatch.setattr(satellite, "QUIET_AFTER", 0.2)
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    quiet_until_said(brain, made, True)
    brain.say("quiet", on=False)
    # Still quiet for a moment, for the last words still leaving the other's speakers.
    assert wait_for(lambda: made._quiet_until <= time.monotonic() + 0.2)
    time.sleep(0.3)
    made.wake.say()
    assert wait_for(lambda: brain.messages("wake"))
    brain.say("stop_listening")


def test_being_quiet_ends_by_itself_if_never_lifted(brain, make, monkeypatch):
    monkeypatch.setattr(satellite, "QUIET_MOST", 0.3)
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    quiet_until_said(brain, made, True)
    time.sleep(0.4)
    made.wake.say()
    assert wait_for(lambda: brain.messages("wake"))
    brain.say("stop_listening")


def test_losing_the_brain_ends_being_quiet(brain, make):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    quiet_until_said(brain, made, True)
    brain.drop()
    assert wait_for(lambda: made._quiet_until == 0)


def test_a_press_still_works_while_nova_speaks_on_another_satellite(brain, make):
    made = pressable(brain, make)
    quiet_until_said(brain, made, True)
    made._pressed()
    assert wait_for(lambda: brain.messages("wake"))
    brain.say("stop_listening")


# Windows' media controls - see docs/decisions/0031

class FakeWindowsMedia:
    """Stands in for WindowsMedia, keeping what it was asked to show - available unless the test says not."""

    available = True
    made = []

    def __init__(self, on_button):
        self.on_button = on_button
        self.shown = []
        self.keys = []
        self.closed = False
        FakeWindowsMedia.made.append(self)

    def show(self, state, track, artist, album, cover=UNCHANGED):
        self.shown.append((state, track, artist, album, "unchanged" if cover is UNCHANGED else cover))

    def release_keys(self):
        self.keys.append("release")

    def take_keys(self):
        self.keys.append("take")

    def close(self):
        self.closed = True


class Unavailable(FakeWindowsMedia):
    available = False


@pytest.fixture
def windows(monkeypatch):
    """Has satellites make a fake WindowsMedia, and gives the list of those made."""
    FakeWindowsMedia.made = []
    monkeypatch.setattr(satellite, "WindowsMedia", FakeWindowsMedia)
    return FakeWindowsMedia.made


def test_a_push_to_talk_satellite_with_media_controls_says_so(brain, make, windows):
    made = pressable(brain, make)
    assert made.media is windows[0]
    assert brain.hellos[0]["media_controls"] is True


def test_without_media_controls_available_the_hello_says_none(brain, make, monkeypatch):
    monkeypatch.setattr(satellite, "WindowsMedia", Unavailable)
    made = pressable(brain, make)
    assert made.media is None
    assert brain.hellos[0]["media_controls"] is False
    # And what the brain says plays is let go.
    brain.say("now_playing", state="playing", track="Song", artist="Band", album="Album")
    brain.say("ping")
    time.sleep(0.2)
    assert connected(made)


def test_a_wake_word_satellite_never_makes_media_controls(brain, make, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("Made for a wake word satellite")

    monkeypatch.setattr(satellite, "WindowsMedia", refuse)
    made = make()
    assert wait_for(lambda: connected(made))
    assert made.media is None
    assert brain.hellos[0]["media_controls"] is False


def test_what_the_brain_says_plays_is_shown_with_the_cover_only_when_it_changes(brain, make, windows):
    made = pressable(brain, make)
    brain.say("now_playing", b"jpeg", state="playing", track="Song", artist="Band", album="Album", cover=True)
    brain.say("now_playing", state="paused", track="Song", artist="Band", album="Album")
    brain.say("now_playing", state="playing", track="Bare", artist="Band", album="Album", cover=False)
    brain.say("now_playing", state="stopped", track="", artist="", album="")
    assert wait_for(lambda: len(made.media.shown) == 4)
    assert made.media.shown == [("playing", "Song", "Band", "Album", b"jpeg"),
                                ("paused", "Song", "Band", "Album", "unchanged"),
                                ("playing", "Bare", "Band", "Album", None),
                                ("stopped", "", "", "", "unchanged")]


def test_a_now_playing_which_makes_no_sense_is_let_go(brain, make, windows, caplog):
    made = pressable(brain, make)
    with caplog.at_level(logging.WARNING):
        brain.say("now_playing", state="rewinding", track="Song", artist="Band", album="Album")
        brain.say("now_playing", track="Song")
        # Names which aren't text are shown as nothing.
        brain.say("now_playing", state="paused", track=7, artist=None, album=["x"])
        assert wait_for(lambda: made.media.shown)
    assert made.media.shown == [("paused", "", "", "", "unchanged")]
    assert len([record for record in caplog.records if "now_playing" in record.getMessage()]) == 2


@pytest.mark.parametrize("action", ["play", "pause", "next", "previous"])
def test_a_button_of_windows_media_controls_goes_to_the_brain(brain, make, windows, action):
    made = pressable(brain, make)
    made.media.on_button(action)
    assert wait_for(lambda: brain.messages("media"))
    assert brain.messages("media") == [{"type": "media", "action": action}]


def test_a_button_with_no_brain_goes_nowhere(brain, make, windows):
    made = pressable(brain, make)
    brain.drop()
    assert wait_for(lambda: not connected(made))
    made.media.on_button("pause")
    assert brain.messages("media") == []


def test_losing_the_brain_clears_the_media_controls(brain, make, windows):
    # The music stops with it, as nothing more of it arrives.
    made = pressable(brain, make)
    brain.say("now_playing", state="playing", track="Song", artist="Band", album="Album")
    assert wait_for(lambda: made.media.shown)
    brain.drop()
    assert wait_for(lambda: made.media.shown[-1][0] == "stopped")


def test_the_media_controls_are_closed_with_the_satellite(brain, make, windows):
    made = pressable(brain, make)
    media = made.media
    made.stop()
    assert wait_for(lambda: made.exited)
    assert media.closed


# Opening and closing things on the PC, and its own volume

class FakePcWindows:
    """Stands in for pc_windows: some programs open, and what was opened, closed and brought to the front."""

    Refused = pc_windows.Refused

    def __init__(self, loads=True):
        self.loads = loads
        self.open = ["Discord", "Notepad"]
        # Open, but Windows won't let Nova close or minimise them.
        self.refusing = []
        self.front = "Notepad"
        self.started = []
        self.fronted = []
        self.closed = []
        self.fronts_closed = 0
        self.hidden = []
        self.fronts_hidden = 0
        self.installed = None

    def load(self):
        return self.loads

    def set_installed(self, items):
        self.installed = [dict(item) for item in items]

    def open_windows(self):
        return list(self.open)

    def close(self, name):
        if name.lower() in [each.lower() for each in self.refusing]:
            raise pc_windows.Refused(next(each for each in self.refusing if each.lower() == name.lower()))
        found = next((each for each in self.open if each.lower() == name.lower()), None)
        if found is not None:
            self.closed.append(found)
        return found

    def close_front(self):
        self.fronts_closed += 1
        return self.front

    def hide(self, name):
        if name.lower() in [each.lower() for each in self.refusing]:
            raise pc_windows.Refused(next(each for each in self.refusing if each.lower() == name.lower()))
        found = next((each for each in self.open if each.lower() == name.lower()), None)
        if found is not None:
            self.hidden.append(found)
        return found

    def hide_front(self):
        self.fronts_hidden += 1
        return self.front

    def ready_to_open(self):
        return frozenset({1})

    def start(self, target):
        self.started.append(target)

    def bring_to_front(self, before, browser=False):
        self.fronted.append((before, browser))


class FakeSystemVolume:
    """
    Stands in for SystemVolume, keeping each change asked of it. Its microphones have names, as
    the computer's do: one of them is the default, and one which is away (a headset switched
    off) can't be reached until it's back.
    """

    available = True

    def __init__(self):
        self.changes = []
        self.closed = False
        self.muted = False
        self.unmutes = 0
        self.fail = False
        self.log = None
        # Whether each microphone is muted, by name; which is the default; and which are away.
        self.mics = {"desk": False}
        # Those with no mute of their own, as a Mac's input with no volume: there, and live.
        self.no_mute = set()
        self.default_mic = "desk"
        # The default for calls, where the computer has another for them than the default device.
        self.calls_mic = None
        self.away = set()
        self.mic_unmutes = 0
        self.mic_fail = False
        self.mic_changes = []
        # Counts the audio the brain has had, when given, so a test can see the microphone is unmuted before any.
        self.recordings = None
        self.audio_before_mic_unmute = None

    @property
    def mic_muted(self):
        """Whether the default microphone is muted."""
        return self.mics[self.default_mic]

    @mic_muted.setter
    def mic_muted(self, muted):
        self.mics[self.default_mic] = muted

    def connect(self, name, muted=False):
        """A headset is switched on: there, as it was left, and the default."""
        self.mics.setdefault(name, muted)
        self.away.discard(name)
        self.default_mic = name

    def disconnect(self, name, default):
        """A headset is switched off: away, as it was, and another microphone is the default."""
        self.away.add(name)
        self.default_mic = default

    def _named(self, device):
        if self.mic_fail:
            raise OSError("no microphone")
        name = self.default_mic if device in (None, "") else device
        if name in self.away or name not in self.mics:
            raise OSError("not there now")
        return name

    def unmute_if_muted(self):
        if self.fail:
            raise TimeoutError("slow")
        if not self.muted:
            return False
        self.muted = False
        self.unmutes += 1
        if self.log is not None:
            self.log.append("unmute")
        return True

    def _unmute_mic(self, name):
        if not self.mics[name]:
            return False
        self.mics[name] = False
        self.mic_unmutes += 1
        if self.recordings is not None:
            self.audio_before_mic_unmute = len(self.recordings())
        if self.log is not None:
            self.log.append("mic unmute")
        return True

    def unmute_microphone_if_muted(self):
        name = self._named(None)
        return name, self._unmute_mic(name)

    def unmute_microphones(self, devices):
        if self.mic_fail:
            raise OSError("no microphone")
        reached = {}
        for device in devices:
            try:
                reached[device] = self._unmute_mic(self._named(device))
            except OSError:
                reached[device] = None
        return reached

    def microphone(self):
        name = self._named(None)
        if name in self.no_mute:
            raise pc_volume.CantBeMuted("no mute")
        return name, self.mics[name]

    def microphones(self):
        names = [self._named(None)]
        if self.calls_mic not in (None, self.default_mic) and self.calls_mic not in self.away:
            names.append(self.calls_mic)
        return [(name, None if name in self.no_mute else self.mics[name]) for name in names]

    def microphone_muted(self):
        return self.microphone()[1]

    def mute_microphone(self, mute, device=None):
        name = self._named(device)
        if name in self.no_mute:
            raise pc_volume.CantBeMuted("no mute")
        self.mic_changes.append(mute)
        self.mics[name] = mute
        if self.log is not None:
            self.log.append("mic mute" if mute else "mic on")
        return name, mute

    def change(self, **change):
        self.changes.append(change)
        return {"level": 30, "muted": change.get("mute") is True}

    def close(self):
        self.closed = True


class NoSystemVolume(FakeSystemVolume):
    available = False


class MutedMicVolume(FakeSystemVolume):
    """Windows' volume with its microphone muted, as Windows keeps it across a restart of the satellite."""

    def __init__(self):
        super().__init__()
        self.mic_muted = True


PC_APPS = [{"id": "aaaaaaaaaaaa", "name": "Fortnite", "kind": "epic",
            "target": "com.epicgames.launcher://apps/fn%3Ax%3AFortnite?action=launch&silent=true",
            "folder": "D:\\Gaming\\Fortnite"},
           {"id": "bbbbbbbbbbbb", "name": "Notepad", "kind": "app", "target": "shell:AppsFolder\\notepad"}]


@pytest.fixture
def pc(monkeypatch, downloads):
    """Has satellites take this for Windows, with fakes of its windows, its apps and its volume."""
    fake = FakePcWindows()
    monkeypatch.setattr(satellite, "_on_windows", lambda: True)
    monkeypatch.setattr(satellite, "pc_windows", fake)
    monkeypatch.setattr(satellite, "pc_apps", types.SimpleNamespace(catalogue=lambda: [dict(app) for app in PC_APPS]))
    monkeypatch.setattr(satellite, "SystemVolume", FakeSystemVolume)
    return fake


def computer_answers(brain):
    return brain.messages("computer_done")


def ask_computer(brain, id, **fields):
    brain.say("computer", id=id, **fields)
    assert wait_for(lambda: any(answer["id"] == id for answer in computer_answers(brain)))
    return next(answer for answer in computer_answers(brain) if answer["id"] == id)


def sent_lists(brain, kind):
    return [json.loads(payload) for message, payload in brain.received if message["type"] == kind]


def test_hello_flags_only_on_windows(brain, make, monkeypatch, downloads):
    # Not on Windows: neither, even with the Windows parts to hand.
    monkeypatch.setattr(satellite, "pc_windows", FakePcWindows())
    monkeypatch.setattr(satellite, "SystemVolume", FakeSystemVolume)
    made = pressable(brain, make)
    assert brain.hellos[-1]["opens"] is False and brain.hellos[-1]["system_volume"] is False
    assert made.system_volume is None and brain.messages("apps") == []
    made.stop()
    assert wait_for(lambda: made.exited)

    # On Windows, but with neither part loading: neither.
    monkeypatch.setattr(satellite, "_on_windows", lambda: True)
    monkeypatch.setattr(satellite, "pc_windows", FakePcWindows(loads=False))
    monkeypatch.setattr(satellite, "SystemVolume", NoSystemVolume)
    made = pressable(brain, make)
    assert brain.hellos[-1]["opens"] is False and brain.hellos[-1]["system_volume"] is False
    made.stop()
    assert wait_for(lambda: made.exited)

    # On Windows with both: both.
    monkeypatch.setattr(satellite, "pc_windows", FakePcWindows())
    monkeypatch.setattr(satellite, "SystemVolume", FakeSystemVolume)
    pressable(brain, make)
    assert brain.hellos[-1]["opens"] is True and brain.hellos[-1]["system_volume"] is True


def test_targets_never_sent(brain, make, pc):
    pressable(brain, make)
    assert wait_for(lambda: sent_lists(brain, "apps"))
    assert sent_lists(brain, "apps")[0] == [{"id": "aaaaaaaaaaaa", "name": "Fortnite", "kind": "epic"},
                                            {"id": "bbbbbbbbbbbb", "name": "Notepad", "kind": "app"}]
    assert not [payload for message, payload in brain.received if b"target" in payload or b"launcher" in payload]
    # Nor where a game is installed, which is kept here, for its windows to be named by.
    assert not [payload for message, payload in brain.received if b"folder" in payload or b"Gaming" in payload]
    assert wait_for(lambda: pc.installed is not None)
    assert pc.installed[0]["folder"] == "D:\\Gaming\\Fortnite"


def test_the_open_windows_are_sent_when_they_change(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "WINDOWS_EVERY", 0.02)
    pressable(brain, make)
    assert wait_for(lambda: sent_lists(brain, "windows"))
    time.sleep(0.1)
    # Looked at again and again, but not sent again, as nothing changed - though, as a brain is reached,
    # a list can be sent twice (see the test below), so what came so far is counted, not taken as one.
    had = len(sent_lists(brain, "windows"))
    assert 1 <= had <= 2 and all(each == ["Discord", "Notepad"] for each in sent_lists(brain, "windows"))
    pc.open = ["Discord"]
    assert wait_for(lambda: len(sent_lists(brain, "windows")) == had + 1)
    assert sent_lists(brain, "windows")[-1] == ["Discord"]


def test_both_lists_are_sent_again_to_a_brain_reached_again(brain, make, pc):
    made = pressable(brain, make)
    assert wait_for(lambda: sent_lists(brain, "apps") and sent_lists(brain, "windows"))
    brain.up = False
    brain.sockets[-1].shutdown(socket.SHUT_RDWR)
    assert wait_for(lambda: not connected(made))
    # Each comes again on the new connection, however many the first had: a list can be sent twice as a brain
    # is reached, in the moment after the link says it's connected and before the satellite has counted it.
    had = {kind: len(sent_lists(brain, kind)) for kind in ("apps", "windows")}
    brain.up = True
    # The link waits two seconds before it tries the brain again.
    assert wait_for(lambda: all(len(sent_lists(brain, kind)) > had[kind] for kind in had), seconds=15)


def test_open_unknown_id_refused(brain, make, pc):
    pressable(brain, make)
    assert ask_computer(brain, "computer-1", action="open", item="cccccccccccc") == {
        "type": "computer_done", "id": "computer-1", "error": satellite.NOT_HERE}
    # Not even what launches one, given as its id.
    assert ask_computer(brain, "computer-2", action="open", item=PC_APPS[1]["target"])["error"] == satellite.NOT_HERE
    assert pc.started == []


def test_open_launches_from_the_list_then_brings_it_to_the_front(brain, make, pc):
    made = pressable(brain, make)
    assert wait_for(lambda: made._apps)
    assert ask_computer(brain, "computer-1", action="open", item="aaaaaaaaaaaa") == {
        "type": "computer_done", "id": "computer-1", "said": "Opening Fortnite."}
    assert pc.started == [PC_APPS[0]["target"]]
    assert wait_for(lambda: pc.fronted == [(frozenset({1}), False)])


@pytest.mark.parametrize("url", ["http://example.com", "file:///C:/Windows/System32/cmd.exe",
                                 "https://user:password@example.com/", "C:\\Windows\\notepad.exe",
                                 "https://example.com/" + "a" * 2000, "javascript:alert(1)", 7])
def test_open_url_rechecked(brain, make, pc, url):
    pressable(brain, make)
    assert ask_computer(brain, "computer-1", action="open_url", url=url)["error"] == \
        "That isn't a web address I can open."
    assert pc.started == []


def test_an_https_address_opens_in_the_browser_which_is_brought_to_the_front(brain, make, pc, caplog):
    pressable(brain, make)
    with caplog.at_level(logging.INFO):
        answer = ask_computer(brain, "computer-1", action="open_url", url="https://www.bbc.co.uk/news?private=1")
    assert answer["said"] == "Opening www.bbc.co.uk."
    assert pc.started == ["https://www.bbc.co.uk/news?private=1"]
    assert wait_for(lambda: pc.fronted == [(frozenset({1}), True)])
    # Only the host is logged.
    assert "private" not in caplog.text


def test_close_answers_with_the_name_closed_or_that_it_isnt_open(brain, make, pc):
    pressable(brain, make)
    assert ask_computer(brain, "computer-1", action="close", name="discord")["said"] == "Closing Discord."
    assert ask_computer(brain, "computer-2", action="close", name="Steam")["error"] == "Steam isn't open."
    assert pc.closed == ["Discord"]


def test_a_program_windows_wont_let_nova_close_or_hide_isnt_called_not_open(brain, make, pc, caplog):
    # "Close Task Manager", with it on the screen, was answered "Task Manager isn't open."
    pressable(brain, make)
    pc.refusing = ["Task Manager"]
    with caplog.at_level(logging.INFO):
        assert ask_computer(brain, "computer-1", action="close", name="task manager")["error"] == (
            "Windows won't let me close Task Manager. It may be running as administrator.")
        assert ask_computer(brain, "computer-2", action="hide", name="task manager")["error"] == (
            "Windows won't let me hide Task Manager. It may be running as administrator.")
    assert "Windows wouldn't let Nova close Task Manager" in caplog.text
    assert pc.closed == [] and pc.hidden == []


def test_close_front_answers_with_the_program_or_nothing_to_close(brain, make, pc):
    pressable(brain, make)
    assert ask_computer(brain, "computer-1", action="close_front")["said"] == "Closing Notepad."
    pc.front = None
    assert ask_computer(brain, "computer-2", action="close_front")["error"] == "There's nothing to close."


def test_hide_answers_with_the_name_hidden_or_that_it_isnt_open(brain, make, pc):
    pressable(brain, make)
    assert ask_computer(brain, "computer-1", action="hide", name="discord")["said"] == "Hiding Discord."
    assert ask_computer(brain, "computer-2", action="hide", name="Steam")["error"] == "Steam isn't open."
    assert pc.hidden == ["Discord"]
    assert pc.closed == []


def test_hide_front_answers_with_the_program_or_nothing_to_hide(brain, make, pc):
    pressable(brain, make)
    assert ask_computer(brain, "computer-1", action="hide_front")["said"] == "Hiding Notepad."
    pc.front = None
    assert ask_computer(brain, "computer-2", action="hide_front")["error"] == "There's nothing to hide."
    assert pc.fronts_closed == 0


def test_an_action_it_doesnt_know_closes_nothing(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite.protocol, "COMPUTER_ACTIONS", satellite.protocol.COMPUTER_ACTIONS + ("tidy",))
    pressable(brain, make)
    assert ask_computer(brain, "computer-1", action="tidy")["error"] == "I can't do that on this computer."
    assert pc.closed == [] and pc.fronts_closed == 0 and pc.hidden == [] and pc.fronts_hidden == 0


def test_volume_answers_with_the_level_and_mute(brain, make, pc):
    made = pressable(brain, make)
    assert ask_computer(brain, "computer-1", action="volume", direction="up", step=5) == {
        "type": "computer_done", "id": "computer-1", "said": "Volume 30 percent.", "level": 30, "muted": False}
    assert ask_computer(brain, "computer-2", action="volume", mute=True)["muted"] is True
    # What makes no sense is left out: a level of true, a step which is text.
    ask_computer(brain, "computer-3", action="volume", level=True, direction="down", step="lots")
    assert made.system_volume.changes == [{"direction": "up", "step": 5}, {"mute": True}, {"direction": "down"}]


def test_muting_windows_by_voice_plays_mic_off_first_and_unmuting_plays_nothing(brain, make, pc):
    made = pressable(brain, make)
    order = made.system_volume.log = []
    made.speaker.play_file = lambda path, **kwargs: (order.append(os.path.basename(path)),
                                                     types.SimpleNamespace(wait=lambda timeout=None: order.append(f"wait {timeout}")))[1]
    real_change = made.system_volume.change
    made.system_volume.change = lambda **change: (order.append(f"change {change}"), real_change(**change))[1]
    ask_computer(brain, "computer-1", action="volume", mute=True)
    # Heard to the end - for at most 1.5 s - before Windows mutes.
    assert order == ["mic_off.wav", "wait 1.5", "change {'mute': True}"]
    order.clear()
    ask_computer(brain, "computer-2", action="volume", mute=False)
    assert order == ["change {'mute': False}"]
    order.clear()
    ask_computer(brain, "computer-3", action="volume", level=20)
    assert order == ["change {'level': 20}"]


def test_a_pc_which_opens_nothing_refuses_to(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "pc_windows", FakePcWindows(loads=False))
    monkeypatch.setattr(satellite, "SystemVolume", NoSystemVolume)
    pressable(brain, make)
    assert ask_computer(brain, "computer-1", action="close_front")["error"] == "I can't do that on this computer."
    assert ask_computer(brain, "computer-3", action="hide_front")["error"] == "I can't do that on this computer."
    assert ask_computer(brain, "computer-2", action="volume", level=10)["error"] == \
        "This computer's volume can't be changed."


def press_on_pc(brain, make, muted=False, fail=False, mic_muted=False, mic_fail=False):
    made = pressable(brain, make)
    made.system_volume.muted, made.system_volume.fail = muted, fail
    made.system_volume.mic_muted, made.system_volume.mic_fail = mic_muted, mic_fail
    made.system_volume.log = order = []
    made.system_volume.recordings = brain.recordings
    made.speaker.play_file = lambda *args, **kwargs: order.append("chime")
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")
    return made, order


def test_a_press_unmutes_a_muted_windows_before_the_chime(brain, make, pc, caplog):
    caplog.set_level("INFO")
    made, order = press_on_pc(brain, make, muted=True)
    assert order == ["unmute", "chime"]
    assert made.system_volume.changes == []
    assert "The computer was muted, so it's unmuted for the press" in caplog.text


def test_a_press_leaves_windows_alone_when_it_is_not_muted(brain, make, pc):
    made, order = press_on_pc(brain, make)
    assert order == ["chime"] and made.system_volume.unmutes == 0 and made.system_volume.changes == []


def test_a_press_which_ends_a_recording_does_not_touch_the_volume(brain, make, pc):
    made = pressable(brain, make)
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    made.system_volume.muted = True
    made._pressed()
    assert wait_for(lambda: brain.messages("audio_end"))
    assert made.system_volume.unmutes == 0 and made.system_volume.muted is True


def test_a_press_works_without_a_system_volume(brain, make, monkeypatch, downloads):
    monkeypatch.setattr(satellite, "_on_windows", lambda: True)
    monkeypatch.setattr(satellite, "pc_windows", FakePcWindows())
    monkeypatch.setattr(satellite, "SystemVolume", NoSystemVolume)
    made = pressable(brain, make)
    assert made.system_volume is None
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")
    assert made.speaker.files() == [os.path.join(made.sounds_folder, "listening.wav")]


def test_a_press_still_chimes_when_windows_does_not_answer(brain, make, pc, caplog):
    made, order = press_on_pc(brain, make, muted=True, fail=True)
    assert order == ["chime"]
    assert "Couldn't check whether the computer is muted (TimeoutError)" in caplog.text


def test_mic_mutes_and_unmutes_windows_microphone(brain, make, pc):
    made = pressable(brain, make)
    assert ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60) == {
        "type": "computer_done", "id": "computer-1", "said": "Microphone muted.", "muted": True}
    assert ask_computer(brain, "computer-2", action="mic", mute=False) == {
        "type": "computer_done", "id": "computer-2", "said": "Microphone on.", "muted": False}
    # Only a true or false, and minutes which are a whole number above 0: anything else is
    # refused, and nothing changes.
    for index, fields in enumerate(({"mute": "yes"}, {"mute": 1}, {"mute": None}, {"mute": True, "minutes": 0},
                                    {"mute": True, "minutes": 2.5}, {"mute": True, "minutes": True})):
        assert ask_computer(brain, f"computer-{index + 3}", action="mic", **fields)["error"] == \
            "I can't do that on this computer."
    assert made.system_volume.mic_changes == [True, False]
    # The output's volume is left alone.
    assert made.system_volume.changes == []


def test_mic_says_why_not_when_windows_microphone_cant_be_reached(brain, make, pc, monkeypatch):
    made = pressable(brain, make)
    made.system_volume.mic_fail = True
    assert ask_computer(brain, "computer-1", action="mic", mute=True)["error"] == \
        "This computer's microphone can't be changed."
    assert made._mic_until is None
    monkeypatch.setattr(satellite, "SystemVolume", NoSystemVolume)
    pressable(brain, make)
    assert ask_computer(brain, "computer-2", action="mic", mute=True)["error"] == \
        "This computer's microphone can't be changed."


# His ruling of 20 Nov: a mute by Nova lasts computer.mic_mute_minutes, an hour by default.

def mic_on_sounds(made):
    return [name for name in made.speaker.files() if name.endswith("mic_on.wav")]


def test_a_mute_by_nova_runs_out_and_the_microphone_comes_back_on_with_a_sound(brain, make, pc, monkeypatch,
                                                                                caplog):
    caplog.set_level("INFO")
    monkeypatch.setattr(satellite, "MINUTE", 0.1)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=2)
    assert made.system_volume.mic_muted is True and os.path.exists(satellite.MIC_MUTE_FILE)
    time.sleep(0.1)
    # Not yet.
    assert made.system_volume.mic_muted is True and mic_on_sounds(made) == []
    assert wait_for(lambda: mic_on_sounds(made))
    assert made.system_volume.mic_muted is False and made.system_volume.mic_unmutes == 1
    assert mic_on_sounds(made) == [os.path.join(made.sounds_folder, "mic_on.wav")]
    assert not os.path.exists(satellite.MIC_MUTE_FILE)
    assert "Nova's mute of the computer's microphone ran out, so it's back on" in caplog.text


def test_a_mute_run_out_after_a_hand_unmute_does_nothing(brain, make, pc, monkeypatch, caplog):
    caplog.set_level("INFO")
    monkeypatch.setattr(satellite, "MINUTE", 0.05)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=1)
    # His mic's own touch button, or Windows.
    made.system_volume.mic_muted = False
    assert wait_for(lambda: made._mic_until is None)
    time.sleep(0.1)
    assert mic_on_sounds(made) == [] and made.system_volume.mic_unmutes == 0
    # Found turned on by hand as the wait looked, or as the hour ran out - whichever came first.
    assert ("ran out, but it was already on" in caplog.text
            or "turned back on by hand, so Nova's mute of it is over" in caplog.text)


def test_unmuting_by_voice_ends_the_mute_and_muting_again_starts_it_again(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MINUTE", 0.5)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=1)
    ask_computer(brain, "computer-2", action="mic", mute=False)
    assert made._mic_until is None and not os.path.exists(satellite.MIC_MUTE_FILE)
    time.sleep(0.6)
    assert mic_on_sounds(made) == []

    # A second mute starts the time again, from then.
    ask_computer(brain, "computer-3", action="mic", mute=True, minutes=3)
    first = made._mic_until
    time.sleep(1)
    ask_computer(brain, "computer-4", action="mic", mute=True, minutes=3)
    assert made._mic_until >= first + 1
    # Past when the first would have run out, still muted - with a second to spare, as a busy machine
    # can be late to look.
    time.sleep(max(0.0, first - time.time()) + 0.1)
    assert made.system_volume.mic_muted is True and mic_on_sounds(made) == []
    assert wait_for(lambda: mic_on_sounds(made))
    assert made.system_volume.mic_muted is False


def test_a_mute_by_nova_outlives_a_restart_of_the_satellite(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MINUTE", 1)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=1)
    until = made._mic_until
    made.stop()
    assert wait_for(lambda: made.exited)
    assert storage.load_json(satellite.MIC_MUTE_FILE) == {"until": until, "devices": ["desk"]}

    # Windows has kept it muted meanwhile.
    monkeypatch.setattr(satellite, "SystemVolume", MutedMicVolume)
    again = pressable(brain, make)
    assert again._mic_until == until and mic_on_sounds(again) == []
    assert wait_for(lambda: mic_on_sounds(again))
    assert again.system_volume.mic_muted is False and not os.path.exists(satellite.MIC_MUTE_FILE)


def test_a_press_holding_the_microphone_open_is_kept_with_the_hour(brain, make, pc):
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=1)
    until = made._mic_until
    assert storage.load_json(satellite.MIC_MUTE_FILE) == {"until": until, "devices": ["desk"]}
    made.longest_request = 30
    made._pressed()
    # The file is written just after the flag is set, so it is the file which is waited for.
    assert wait_for(lambda: storage.load_json(satellite.MIC_MUTE_FILE) == {
        "until": until, "devices": ["desk"], "held_open": True, "opened": "desk"})
    assert made._mic_held_open
    brain.say("stop_listening")
    end_turn(brain)
    assert wait_for(lambda: storage.load_json(satellite.MIC_MUTE_FILE) == {"until": until, "devices": ["desk"]})
    assert not made._mic_held_open


def test_a_microphone_left_open_by_a_turn_which_didnt_finish_is_muted_again(brain, make, pc, monkeypatch, caplog):
    # The satellite restarted in the middle of a press's turn: the microphone is on, but not by hand.
    caplog.set_level("INFO")
    until = time.time() + 600
    storage.save_json(satellite.MIC_MUTE_FILE, {"until": until, "held_open": True})
    made = pressable(brain, make)
    assert wait_for(lambda: made.system_volume.mic_muted is True)
    assert made._mic_until == until
    # The hour an older Nova kept named no microphone: it's the default one, by its name from now on.
    assert wait_for(lambda: storage.load_json(satellite.MIC_MUTE_FILE) == {"until": until, "devices": ["desk"]})
    assert "left open by a turn that didn't finish, so it's muted again" in caplog.text
    assert mic_on_sounds(made) == []


def test_a_voice_mute_or_unmute_during_a_held_turn_clears_the_flag_in_the_file(brain, make, pc):
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=1)
    made.longest_request = 30
    made._pressed()
    assert wait_for(lambda: made._mic_held_open)
    ask_computer(brain, "computer-2", action="mic", mute=True, minutes=1)
    assert "held_open" not in storage.load_json(satellite.MIC_MUTE_FILE)


def test_a_voice_unmute_during_a_held_turn_ends_the_hour_in_the_file(brain, make, pc):
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=1)
    made.longest_request = 30
    made._pressed()
    assert wait_for(lambda: storage.load_json(satellite.MIC_MUTE_FILE).get("held_open") is True)
    ask_computer(brain, "computer-3", action="mic", mute=False, minutes=1)
    assert not os.path.exists(satellite.MIC_MUTE_FILE)


def test_an_hour_which_ran_out_with_a_turn_open_is_not_muted_again(brain, make, pc, monkeypatch):
    storage.save_json(satellite.MIC_MUTE_FILE, {"until": time.time() - 5, "held_open": True})
    made = pressable(brain, make)
    assert wait_for(lambda: not os.path.exists(satellite.MIC_MUTE_FILE))
    assert made.system_volume.mic_muted is False


def test_a_mute_which_ran_out_while_the_satellite_was_off_ends_as_it_starts(brain, make, pc, monkeypatch):
    storage.save_json(satellite.MIC_MUTE_FILE, {"until": time.time() - 5})
    monkeypatch.setattr(satellite, "SystemVolume", MutedMicVolume)
    made = make(satellite={"trigger": "push_to_talk"})
    assert wait_for(lambda: mic_on_sounds(made))
    assert made.system_volume.mic_muted is False


# A press while the microphone is muted: on for the turn, muted again when the brain ends it.

def end_turn(brain):
    """The brain's end of a turn, after any question and its answer."""
    brain.say("allow", kind="announcement")


def test_a_press_unmutes_a_muted_microphone_for_the_turn_only(brain, make, pc, caplog):
    caplog.set_level("INFO")
    made, order = press_on_pc(brain, make, mic_muted=True)
    # On before the press sound, which comes before any of the recording is sent.
    assert order == ["mic unmute", "chime"]
    assert made.system_volume.audio_before_mic_unmute == 0
    assert "The computer's microphone was muted, so it's unmuted for this turn" in caplog.text
    # Still on once the recording has ended: the turn isn't over until the brain says.
    time.sleep(0.2)
    assert made.system_volume.mic_muted is False
    end_turn(brain)
    assert wait_for(lambda: "mic mute" in order)
    assert order == ["mic unmute", "chime", "mic mute"] and made.system_volume.mic_muted is True
    assert "The computer's microphone is muted again, as it was before the press" in caplog.text


def test_the_microphone_stays_on_for_the_answer_to_a_question(brain, make, pc):
    # "The microphone or the sound?", or "Shut down the PC?": heard without another press.
    made, order = press_on_pc(brain, make, mic_muted=True)
    assert wait_for(lambda: made._recording is None)
    sent = len(brain.recordings())
    brain.say("listen")
    assert wait_for(lambda: len(brain.recordings()) >= sent + 2)
    assert made.system_volume.mic_muted is False
    brain.say("stop_listening")
    time.sleep(0.2)
    assert made.system_volume.mic_muted is False and made.system_volume.mic_changes == []
    end_turn(brain)
    assert wait_for(lambda: made.system_volume.mic_muted is True)
    assert made.system_volume.mic_changes == [True]


def test_losing_the_brain_mid_turn_mutes_the_microphone_again(brain, make, pc):
    made, order = press_on_pc(brain, make, mic_muted=True)
    assert made.system_volume.mic_muted is False
    brain.drop()
    assert wait_for(lambda: made.system_volume.mic_muted is True)
    assert made.system_volume.mic_changes == [True]


def test_stopping_the_satellite_mid_turn_mutes_the_microphone_again(brain, make, pc):
    made, order = press_on_pc(brain, make, mic_muted=True)
    volume = made.system_volume
    made.stop()
    assert wait_for(lambda: made.exited)
    assert volume.mic_muted is True and volume.closed


def test_the_end_of_the_turn_before_doesnt_mute_a_press_still_recording(brain, make, pc):
    made = pressable(brain, make)
    made.longest_request = 30
    made.system_volume.mic_muted = True
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    # The allow of the turn before, arriving as this one began.
    end_turn(brain)
    time.sleep(0.2)
    assert made.system_volume.mic_muted is False
    brain.say("stop_listening")
    end_turn(brain)
    assert wait_for(lambda: made.system_volume.mic_muted is True)


@pytest.mark.parametrize("ends", ["key", "limit"])
def test_however_the_recording_ends_the_turns_end_mutes_the_microphone_again(brain, make, pc, ends):
    made = pressable(brain, make)
    made.longest_request = 0.3 if ends == "limit" else 30
    made.system_volume.mic_muted = True
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    if ends == "key":
        made._pressed()
    assert wait_for(lambda: brain.messages("audio_end") == [{"type": "audio_end", "reason":
                                                             "pressed" if ends == "key" else "limit"}])
    time.sleep(0.2)
    assert made.system_volume.mic_muted is False
    end_turn(brain)
    assert wait_for(lambda: made.system_volume.mic_muted is True)
    assert made.system_volume.mic_unmutes == 1 and made.system_volume.mic_changes == [True]


def test_a_second_press_in_the_turn_still_leaves_the_mute_owed(brain, make, pc):
    # Pressed again before the turn's end - over a reply, or while the brain thinks - finds the
    # microphone on; the turn's end must still mute it.
    made, order = press_on_pc(brain, make, mic_muted=True)
    assert wait_for(lambda: made._recording is None)
    sent = len(brain.recordings())
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= sent + 2)
    brain.say("stop_listening")
    end_turn(brain)
    assert wait_for(lambda: made.system_volume.mic_muted is True)


def test_a_press_the_brain_never_hears_mutes_the_microphone_again(brain, make, pc, monkeypatch):
    # Lost just as the press began: no turn, and maybe no disconnect, follows to mute it.
    made = pressable(brain, make)
    made.system_volume.mic_muted = True
    sending = made.link.send
    monkeypatch.setattr(made.link, "send", lambda kind, *args, **fields: False if kind == "audio"
                        else sending(kind, *args, **fields))
    made._pressed()
    assert wait_for(lambda: made.system_volume.mic_unmutes == 1)
    assert wait_for(lambda: made.system_volume.mic_muted is True)
    assert made.system_volume.mic_changes == [True]


def test_a_hand_mute_during_a_press_is_undone_when_the_hour_runs_out(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MINUTE", 0.6)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=1)
    made.longest_request = 30
    made._pressed()
    assert wait_for(lambda: made._mic_held_open)
    # His mic's touch button, during the turn.
    made.system_volume.mic_muted = True
    assert wait_for(lambda: mic_on_sounds(made))
    # The sound says it's on, so it is.
    assert made.system_volume.mic_muted is False
    brain.say("stop_listening")


def test_a_hand_mute_after_a_hand_unmute_is_never_undone_by_the_hour(brain, make, pc, monkeypatch, caplog):
    # Nova mutes at 10:00, he unmutes by touch at 10:05 and mutes by touch at 10:30: at 11:00 his
    # own mute stands, and nothing plays.
    caplog.set_level("INFO")
    monkeypatch.setattr(satellite, "MINUTE", 0.6)
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=1)
    time.sleep(0.05)
    made.system_volume.mic_muted = False
    assert wait_for(lambda: made._mic_until is None)
    # The hour ends in memory first, then in its file, then in the log.
    assert wait_for(lambda: not os.path.exists(satellite.MIC_MUTE_FILE))
    assert wait_for(lambda: "turned back on by hand, so Nova's mute of it is over" in caplog.text)
    made.system_volume.mic_muted = True
    time.sleep(0.8)
    assert made.system_volume.mic_muted is True and made.system_volume.mic_unmutes == 0
    assert mic_on_sounds(made) == []


def test_a_press_holding_the_microphone_open_doesnt_end_the_hour(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MINUTE", 60)
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    until = made._mic_until
    made.longest_request = 30
    made._pressed()
    assert wait_for(lambda: made._mic_held_open and made.system_volume.mic_muted is False)
    time.sleep(0.2)
    assert made._mic_until == until
    brain.say("stop_listening")
    end_turn(brain)
    assert wait_for(lambda: made.system_volume.mic_muted is True)
    time.sleep(0.1)
    assert made._mic_until == until


def test_a_microphone_which_cant_be_looked_at_is_logged_once(brain, make, pc, monkeypatch, caplog):
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    until = made._mic_until
    made.system_volume.mic_fail = True
    time.sleep(0.2)
    assert caplog.text.count("Couldn't look at whether the computer's microphone is muted (OSError)") == 1
    assert made._mic_until == until


def test_the_wait_for_the_hour_looks_at_the_clock_again(brain, make, pc, monkeypatch):
    # Windows counts a wait's time only while the PC is awake, so after a sleep the clock has
    # moved on further than the wait knows: it's looked at again every MIC_LOOK_EVERY.
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.05)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    time.sleep(0.1)
    # The PC slept past it: the clock says it's due, with nothing to wake the wait.
    with made._mic_lock:
        made._mic_until = time.time() - 1
    assert wait_for(lambda: mic_on_sounds(made))
    assert made.system_volume.mic_muted is False


def test_a_press_keeps_the_hour_of_a_mute_by_nova(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MINUTE", 60)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    until = made._mic_until
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")
    end_turn(brain)
    assert wait_for(lambda: made.system_volume.mic_changes == [True, True])
    assert made.system_volume.mic_muted is True and made._mic_until == until


def test_a_mute_running_out_during_a_press_leaves_the_microphone_on(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MINUTE", 0.6)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=1)
    # Long enough that it's the brain which ends it.
    made.longest_request = 30
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    assert made._mic_held_open
    # The hour runs out while he talks: its sound plays, and the turn's end leaves it on.
    assert wait_for(lambda: mic_on_sounds(made))
    brain.say("stop_listening")
    end_turn(brain)
    time.sleep(0.2)
    assert made.system_volume.mic_muted is False and made.system_volume.mic_changes == [True]


def test_unmuting_by_voice_after_a_press_leaves_the_microphone_on(brain, make, pc):
    made = pressable(brain, make)
    made.system_volume.mic_muted = True
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")
    # "Unmute the mic", said in the turn: the press's mute again is let go.
    ask_computer(brain, "computer-1", action="mic", mute=False)
    end_turn(brain)
    time.sleep(0.2)
    assert made.system_volume.mic_muted is False and made.system_volume.mic_changes == [False]


def test_a_press_leaves_the_microphone_alone_when_it_is_not_muted(brain, make, pc):
    made, order = press_on_pc(brain, make)
    time.sleep(0.1)
    assert order == ["chime"] and made.system_volume.mic_unmutes == 0 and made.system_volume.mic_changes == []


def test_a_press_goes_on_when_the_microphone_cant_be_reached(brain, make, pc, caplog):
    made, order = press_on_pc(brain, make, muted=True, mic_fail=True)
    assert order == ["unmute", "chime"]
    assert "Couldn't check whether the computer's microphone is muted (OSError)" in caplog.text


# A mute is of a named microphone: a headset arriving or leaving during the hour changes which
# one is the default, and never which ones Nova muted.

def muted_with_a_headset_on(brain, make, minutes=60):
    """Nova mutes the desk microphone, a headset is switched on, and Nova has muted that too."""
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=minutes)
    made.system_volume.connect("headset")
    assert wait_for(lambda: made.system_volume.mics["headset"] is True)
    return made


def test_a_headset_arriving_during_a_mute_by_nova_is_muted_too_and_the_hour_goes_on(brain, make, pc, monkeypatch,
                                                                                     caplog):
    caplog.set_level("INFO")
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    until = made._mic_until
    # Windows makes its microphone the default, unmuted.
    made.system_volume.connect("headset")
    assert wait_for(lambda: made.system_volume.mics["headset"] is True)
    time.sleep(0.1)
    # He asked not to be heard: both are muted, and a different microphone being on was never his hand.
    assert made.system_volume.mics == {"desk": True, "headset": True} and made._mic_until == until
    assert storage.load_json(satellite.MIC_MUTE_FILE) == {"until": until, "devices": ["desk", "headset"]}
    assert "became the computer's default during Nova's mute, so it's muted too" in caplog.text
    assert "turned back on by hand" not in caplog.text and mic_on_sounds(made) == []


def test_every_microphone_nova_muted_comes_back_on_when_the_hour_runs_out(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MINUTE", 0.5)
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = muted_with_a_headset_on(brain, make, minutes=1)
    assert wait_for(lambda: mic_on_sounds(made))
    assert made.system_volume.mics == {"desk": False, "headset": False}
    assert len(mic_on_sounds(made)) == 1 and not os.path.exists(satellite.MIC_MUTE_FILE)


def test_a_microphone_which_is_away_when_the_hour_ends_is_turned_back_on_when_its_back(brain, make, pc, monkeypatch,
                                                                                        caplog):
    caplog.set_level("INFO")
    monkeypatch.setattr(satellite, "MINUTE", 0.5)
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = muted_with_a_headset_on(brain, make, minutes=1)
    volume = made.system_volume
    # The headset is switched off, muted as Nova left it, and the desk microphone is the default again.
    volume.disconnect("headset", default="desk")
    assert wait_for(lambda: mic_on_sounds(made))
    assert volume.mics == {"desk": False, "headset": True}
    # Not forgotten: written down with no hour, and looked for.
    kept = storage.load_json(satellite.MIC_MUTE_FILE)
    # With when the mute ended, from which its seven days run.
    assert kept == {"devices": ["headset"], "since": kept["since"]} and 0 <= time.time() - kept["since"] < 5
    assert "so that one is turned back on when it's next there" in caplog.text
    time.sleep(0.1)
    assert volume.mics["headset"] is True
    volume.connect("headset")
    assert wait_for(lambda: volume.mics["headset"] is False)
    assert wait_for(lambda: not os.path.exists(satellite.MIC_MUTE_FILE))
    assert wait_for(lambda: len(mic_on_sounds(made)) == 2)
    assert "A microphone Nova muted is there again, so it's back on" in caplog.text


def test_a_microphone_still_owed_is_turned_back_on_by_the_next_nova(brain, make, pc, monkeypatch):
    # The hour ended, or Nova was quit, with the headset switched off: the file outlives a restart.
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    storage.save_json(satellite.MIC_MUTE_FILE, {"devices": ["headset"]})
    made = pressable(brain, make)
    volume = made.system_volume
    time.sleep(0.1)
    assert made._mic_until is None and os.path.exists(satellite.MIC_MUTE_FILE)
    volume.connect("headset", muted=True)
    assert wait_for(lambda: volume.mics["headset"] is False)
    assert wait_for(lambda: not os.path.exists(satellite.MIC_MUTE_FILE))


# A microphone which never comes back isn't looked for for ever, and one he mutes by hand long
# after is not Nova's to turn on.

def owed_since(days_ago, **more):
    """A file as Nova leaves it when a mute ended with the headset away, that many days ago."""
    storage.save_json(satellite.MIC_MUTE_FILE, {"devices": ["headset"], "since": time.time() - days_ago * 86400, **more})


def test_a_microphone_nova_muted_is_forgotten_seven_days_after_the_mute_ended(brain, make, pc, monkeypatch, caplog):
    caplog.set_level("INFO")
    assert satellite.MIC_OWED_FOR == 7 * 24 * 60 * 60
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    owed_since(7.01)
    made = pressable(brain, make)
    assert wait_for(lambda: not os.path.exists(satellite.MIC_MUTE_FILE))
    assert made._mic_devices == []
    assert "hasn't been there for 7 days since Nova's mute ended, so Nova no longer looks for it" in caplog.text
    # Back at last, muted - by his own hand, for all Nova knows: left as it is.
    made.system_volume.connect("headset", muted=True)
    time.sleep(0.15)
    assert made.system_volume.mics["headset"] is True and mic_on_sounds(made) == []


def test_a_microphone_nova_muted_is_still_turned_back_on_within_the_seven_days(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    owed_since(6.9)
    made = pressable(brain, make)
    time.sleep(0.1)
    assert made._mic_devices == ["headset"] and os.path.exists(satellite.MIC_MUTE_FILE)
    made.system_volume.connect("headset", muted=True)
    assert wait_for(lambda: made.system_volume.mics["headset"] is False)
    assert wait_for(lambda: not os.path.exists(satellite.MIC_MUTE_FILE))


def test_the_seven_days_run_out_while_nova_runs_too(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    owed_since(0)
    made = pressable(brain, make)
    time.sleep(0.1)
    assert made._mic_devices == ["headset"]
    # They run out only now it has been seen owed, however long the satellite took to start.
    monkeypatch.setattr(satellite, "MIC_OWED_FOR", 0.05)
    assert wait_for(lambda: not os.path.exists(satellite.MIC_MUTE_FILE))
    assert made._mic_devices == []


def test_a_new_mute_starts_the_seven_days_again_when_it_ends(brain, make, pc, monkeypatch):
    # Muted again in a new hour, the microphone is Nova's again: its days run from that mute's end.
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    owed_since(6.9)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    until = made._mic_until
    assert storage.load_json(satellite.MIC_MUTE_FILE) == {"until": until, "devices": ["headset", "desk"]}
    ask_computer(brain, "computer-2", action="mic", mute=False)
    kept = storage.load_json(satellite.MIC_MUTE_FILE)
    assert kept["devices"] == ["headset"] and 0 <= time.time() - kept["since"] < 5


def test_a_file_of_owed_microphones_with_no_date_counts_its_days_from_now(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    storage.save_json(satellite.MIC_MUTE_FILE, {"devices": ["headset"], "since": "yesterday"})
    made = pressable(brain, make)
    time.sleep(0.1)
    assert made._mic_devices == ["headset"] and 0 <= time.time() - made._mic_owed_since < 5


def test_the_default_microphone_turned_on_by_hand_ends_the_mute_for_every_microphone(brain, make, pc, monkeypatch,
                                                                                      caplog):
    caplog.set_level("INFO")
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = muted_with_a_headset_on(brain, make)
    # The headset's own button, or Windows: the one programs hear is on by his hand.
    made.system_volume.mics["headset"] = False
    assert wait_for(lambda: made._mic_until is None)
    assert wait_for(lambda: made.system_volume.mics == {"desk": False, "headset": False})
    assert wait_for(lambda: not os.path.exists(satellite.MIC_MUTE_FILE))
    assert wait_for(lambda: "turned back on by hand, so Nova's mute of it is over" in caplog.text)
    assert mic_on_sounds(made) == []


def test_a_microphone_nova_muted_which_comes_back_on_is_muted_again_and_never_taken_for_his_hand(
        brain, make, pc, monkeypatch, caplog):
    caplog.set_level("INFO")
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = muted_with_a_headset_on(brain, make)
    until = made._mic_until
    volume = made.system_volume
    volume.disconnect("headset", default="desk")
    time.sleep(0.15)
    # It comes back with its mute forgotten, as some headsets do: nobody turned it on.
    volume.mics["headset"] = False
    volume.connect("headset")
    assert wait_for(lambda: volume.mics["headset"] is True)
    time.sleep(0.1)
    assert made._mic_until == until and volume.mics == {"desk": True, "headset": True}
    assert "was on when it was next the default, so it's muted again" in caplog.text
    assert "turned back on by hand" not in caplog.text


def test_a_microphone_found_on_as_nova_starts_in_its_hour_is_muted_again(brain, make, pc, monkeypatch):
    # Nothing saw it turned on, so it can't be told from one which came back on by itself: the
    # hour is still running, and he asked not to be heard.
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    until = time.time() + 600
    storage.save_json(satellite.MIC_MUTE_FILE, {"until": until, "devices": ["desk"]})
    made = pressable(brain, make)
    assert wait_for(lambda: made.system_volume.mic_muted is True)
    assert made._mic_until == until
    # From then on a hand unmute is seen, and ends it as ever.
    time.sleep(0.1)
    made.system_volume.mic_muted = False
    assert wait_for(lambda: made._mic_until is None)
    assert made.system_volume.mic_muted is False


def test_unmuting_by_voice_turns_back_on_every_microphone_nova_muted(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = muted_with_a_headset_on(brain, make)
    assert ask_computer(brain, "computer-2", action="mic", mute=False)["muted"] is False
    assert made.system_volume.mics == {"desk": False, "headset": False}
    assert made._mic_until is None and not os.path.exists(satellite.MIC_MUTE_FILE)


def test_quit_turns_back_on_every_microphone_nova_muted(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = pressable(brain, make, tray=FakeTray)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    made.system_volume.connect("headset")
    assert wait_for(lambda: made.system_volume.mics["headset"] is True)
    made.tray.on_choice("quit")
    assert wait_for(lambda: made.exited)
    assert made.system_volume.mics == {"desk": False, "headset": False}
    assert not os.path.exists(satellite.MIC_MUTE_FILE) and len(mic_on_sounds(made)) == 1


def test_a_microphone_muted_already_when_it_becomes_the_default_is_not_novas_to_turn_back_on(brain, make, pc,
                                                                                              monkeypatch):
    monkeypatch.setattr(satellite, "MINUTE", 0.5)
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=1)
    # Its own switch had it muted before it was ever the default.
    made.system_volume.connect("headset", muted=True)
    assert wait_for(lambda: mic_on_sounds(made))
    assert made.system_volume.mics == {"desk": False, "headset": True}
    assert not os.path.exists(satellite.MIC_MUTE_FILE)


def test_a_press_mutes_again_the_microphone_it_opened_whichever_is_the_default_by_then(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    until = made._mic_until
    made.longest_request = 30
    made._pressed()
    assert wait_for(lambda: made._mic_held_open and made.system_volume.mics["desk"] is False)
    # A headset is switched on in the middle of the turn.
    made.system_volume.connect("headset")
    brain.say("stop_listening")
    end_turn(brain)
    # The desk microphone, which the press opened, is muted again by its name; and the new default too.
    assert wait_for(lambda: made.system_volume.mics == {"desk": True, "headset": True})
    assert made._mic_until == until


def test_a_microphone_gone_before_the_turn_could_mute_it_again_is_muted_when_it_is_next_the_default(
        brain, make, pc, monkeypatch, caplog):
    caplog.set_level("INFO")
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = pressable(brain, make)
    volume = made.system_volume
    volume.connect("headset")
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    until = made._mic_until
    made.longest_request = 30
    made._pressed()
    assert wait_for(lambda: made._mic_held_open and volume.mics["headset"] is False)
    # Switched off mid-turn, on as the press left it.
    volume.disconnect("headset", default="desk")
    brain.say("stop_listening")
    end_turn(brain)
    assert wait_for(lambda: not made._mic_held_open)
    assert "Couldn't mute the computer's microphone again after the recording (OSError)" in caplog.text
    assert wait_for(lambda: volume.mics["desk"] is True)
    # Back, and on: Nova's own press left it so, which is not his hand, and the hour goes on.
    volume.connect("headset")
    assert wait_for(lambda: volume.mics["headset"] is True)
    assert made._mic_until == until and "turned back on by hand" not in caplog.text


def test_an_hour_kept_by_an_older_nova_takes_the_default_microphone_for_its_own(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    monkeypatch.setattr(satellite, "SystemVolume", MutedMicVolume)
    until = time.time() + 600
    storage.save_json(satellite.MIC_MUTE_FILE, {"until": until})
    made = pressable(brain, make)
    assert wait_for(lambda: storage.load_json(satellite.MIC_MUTE_FILE) == {"until": until, "devices": ["desk"]})
    # And it is still his to turn back on by hand, as before.
    made.system_volume.mic_muted = False
    assert wait_for(lambda: made._mic_until is None and not os.path.exists(satellite.MIC_MUTE_FILE))


def test_a_new_default_microphone_which_cant_be_muted_is_logged_once_and_the_hour_goes_on(brain, make, pc,
                                                                                         monkeypatch, caplog):
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    until = made._mic_until
    volume = made.system_volume
    mute = volume.mute_microphone

    def refuse(muted, device=None):
        if volume.default_mic == "headset":
            raise OSError("no volume to set")
        return mute(muted, device)

    volume.mute_microphone = refuse
    volume.connect("headset")
    time.sleep(0.2)
    assert caplog.text.count("and it couldn't be muted (OSError)") == 1
    assert made._mic_until == until and volume.mics == {"desk": True, "headset": False}
    # Still failing at the look after: he is told it's live, once.
    assert caplog.text.count(LIVE_LOGGED) == 1 and made._app_state().reason == "mic_live"


def test_the_watch_has_a_new_default_microphone_muted_within_its_look(brain, make, pc, monkeypatch):
    # The hour's own look is each MIC_LOOK_EVERY: with an icon, its two-second watch wakes it.
    monkeypatch.setattr(satellite, "MIC_WATCH", 0.02)
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 1000)
    made = pressable(brain, make, tray=FakeTray)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    time.sleep(0.1)
    made.system_volume.connect("headset")
    assert wait_for(lambda: made.system_volume.mics["headset"] is True)
    assert wait_for(lambda: made._app_state().mic_muted is True)


# A microphone which arrives during Nova's mute and can't be muted is live though he asked not
# to be heard: he is told, once for each microphone in each mute, on the icon and its menu and
# in the log. (Said aloud too once a satellite can ask the brain to say something.)

LIVE_LOGGED = "A microphone which became the computer's default during Nova's mute can't be muted, so it's live"


def test_a_microphone_which_arrives_and_cant_be_muted_is_said_on_the_icon_and_once_in_the_log(brain, make, pc,
                                                                                              monkeypatch, caplog):
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = pressable(brain, make, tray=FakeTray)
    volume = made.system_volume
    volume.no_mute.add("headset")
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    until = made._mic_until
    assert made._app_state().reason != "mic_live"
    volume.connect("headset")
    assert wait_for(lambda: made._app_state().reason == "mic_live")
    # The tray is told, so the hover and the menu's first line say it without being opened.
    told = len(made.tray.changes)
    assert wait_for(lambda: len(made.tray.changes) >= told) and made._app_state().mic_muted is None
    # The look shows it on the icon under its lock, then writes the mute's file, and logs it only once it has let
    # go: the line, the last of the three, is waited for, then looked for again a moment on, as it is said once.
    assert wait_for(lambda: caplog.text.count(LIVE_LOGGED) == 1)
    time.sleep(0.15)
    assert caplog.text.count(LIVE_LOGGED) == 1
    # The hour goes on for the microphone Nova did mute, and what he was told of is kept with it.
    assert made._mic_until == until and volume.mics["desk"] is True
    assert storage.load_json(satellite.MIC_MUTE_FILE) == {"until": until, "devices": ["desk"], "told": ["headset"]}

    # Switched off: nothing is live, and the icon says nothing.
    volume.disconnect("headset", default="desk")
    assert wait_for(lambda: made._app_state().reason != "mic_live")
    assert made._app_state().mic_muted is True
    # Switched on again in the same mute: shown again, as it is live again, but not logged again.
    volume.connect("headset")
    assert wait_for(lambda: made._app_state().reason == "mic_live")
    time.sleep(0.1)
    assert caplog.text.count(LIVE_LOGGED) == 1


def test_a_live_microphone_is_said_again_in_the_next_mute_and_never_once_the_mute_is_over(brain, make, pc,
                                                                                          monkeypatch, caplog):
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = pressable(brain, make, tray=FakeTray)
    volume = made.system_volume
    volume.no_mute.add("headset")
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    volume.connect("headset")
    assert wait_for(lambda: made._app_state().reason == "mic_live")
    # The look shows it on the icon under its lock, and logs it only once it has let go, so the line is waited for.
    assert wait_for(lambda: caplog.text.count(LIVE_LOGGED) == 1)
    # The mute ends (from the menu's own line it couldn't, being greyed: the desk one by voice).
    volume.disconnect("headset", default="desk")
    ask_computer(brain, "computer-2", action="mic", mute=False)
    assert made._app_state().reason != "mic_live" and not os.path.exists(satellite.MIC_MUTE_FILE)
    volume.connect("headset")
    time.sleep(0.15)
    # No mute is running, so a live microphone is nothing to remark on.
    assert made._app_state().reason != "mic_live" and caplog.text.count(LIVE_LOGGED) == 1
    volume.disconnect("headset", default="desk")
    ask_computer(brain, "computer-3", action="mic", mute=True, minutes=60)
    volume.connect("headset")
    assert wait_for(lambda: made._app_state().reason == "mic_live")
    assert wait_for(lambda: caplog.text.count(LIVE_LOGGED) == 2)


def test_a_live_microphone_is_said_aloud_once_for_each_microphone_in_each_mute(brain, make, pc, monkeypatch):
    # He asked not to be heard, and is: the icon and the log said so, and Nova said nothing.
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = pressable(brain, make, tray=FakeTray)
    volume = made.system_volume
    volume.no_mute.update({"headset", "webcam"})
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    assert brain.messages("say") == []
    live_said = [{"type": "say", "what": "mic_live"}]
    volume.connect("headset")
    assert wait_for(lambda: brain.messages("say") == live_said)
    # Switched off and on again in the same mute: he has been told of that one.
    volume.disconnect("headset", default="desk")
    assert wait_for(lambda: made._app_state().reason != "mic_live")
    volume.connect("headset")
    assert wait_for(lambda: made._app_state().reason == "mic_live")
    time.sleep(0.1)
    assert brain.messages("say") == live_said
    # Another microphone which can't be muted is another he is being heard through.
    volume.connect("webcam")
    assert wait_for(lambda: brain.messages("say") == live_said * 2)
    # And the same one again in the next mute.
    volume.disconnect("webcam", default="desk")
    volume.disconnect("headset", default="desk")
    ask_computer(brain, "computer-2", action="mic", mute=False)
    ask_computer(brain, "computer-3", action="mic", mute=True, minutes=60)
    volume.connect("headset")
    assert wait_for(lambda: brain.messages("say") == live_said * 3)


def test_a_mute_which_fails_once_is_tried_again_before_he_is_told_anything(brain, make, pc, monkeypatch, caplog):
    # One slow answer from the computer is not a microphone which can't be muted.
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = pressable(brain, make, tray=FakeTray)
    volume = made.system_volume
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    mute, tries = volume.mute_microphone, []

    def slow_once(muted, device=None):
        tries.append(device)
        if len(tries) == 1:
            raise TimeoutError("slow")
        return mute(muted, device)

    volume.mute_microphone = slow_once
    volume.connect("headset")
    assert wait_for(lambda: volume.mics["headset"] is True)
    time.sleep(0.1)
    assert LIVE_LOGGED not in caplog.text and made._app_state().reason != "mic_live"


def test_what_he_was_told_of_a_live_microphone_outlives_a_restart(brain, make, pc, monkeypatch, caplog):
    # An update in the middle of the mute: the icon still says it, and the log doesn't say it twice.
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)

    class WithAHeadsetWhichCantBeMuted(FakeSystemVolume):
        def __init__(self):
            super().__init__()
            self.mics = {"desk": True, "headset": False}
            self.no_mute.add("headset")
            self.default_mic = "headset"

    monkeypatch.setattr(satellite, "SystemVolume", WithAHeadsetWhichCantBeMuted)
    until = time.time() + 600
    storage.save_json(satellite.MIC_MUTE_FILE, {"until": until, "devices": ["desk"], "told": ["headset"]})
    made = pressable(brain, make, tray=FakeTray)
    assert wait_for(lambda: made._app_state().reason == "mic_live")
    time.sleep(0.1)
    assert LIVE_LOGGED not in caplog.text
    assert storage.load_json(satellite.MIC_MUTE_FILE) == {"until": until, "devices": ["desk"], "told": ["headset"]}


# Windows has a second default microphone, for calls, which programs such as Discord listen to.

def with_a_headset_for_calls(made):
    """The desk microphone is the default device, and a headset's the default for calls."""
    made.system_volume.mics["headset"] = False
    made.system_volume.calls_mic = "headset"
    return made.system_volume


def test_the_default_microphone_for_calls_is_muted_too_and_comes_back_with_the_rest(brain, make, pc, monkeypatch,
                                                                                     caplog):
    caplog.set_level("INFO")
    monkeypatch.setattr(satellite, "MINUTE", 3)
    made = pressable(brain, make)
    volume = with_a_headset_for_calls(made)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=1)
    until = made._mic_until
    # At once, not at the hour's next slice: the mute itself wakes the look.
    assert wait_for(lambda: volume.mics == {"desk": True, "headset": True}, seconds=2)
    assert wait_for(lambda: storage.load_json(satellite.MIC_MUTE_FILE) == {"until": until,
                                                                        "devices": ["desk", "headset"]})
    assert wait_for(lambda: "The computer's default microphone for calls is another one, so it's muted too"
                    in caplog.text)
    assert wait_for(lambda: mic_on_sounds(made))
    assert volume.mics == {"desk": False, "headset": False}
    assert len(mic_on_sounds(made)) == 1 and not os.path.exists(satellite.MIC_MUTE_FILE)


def test_the_microphone_for_calls_turned_on_by_hand_ends_the_mute_as_the_default_one_does(brain, make, pc,
                                                                                         monkeypatch, caplog):
    caplog.set_level("INFO")
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    made = pressable(brain, make)
    volume = with_a_headset_for_calls(made)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    assert wait_for(lambda: volume.mics["headset"] is True)
    time.sleep(0.1)
    # The headset's own button: he means to be heard on his call.
    volume.mics["headset"] = False
    assert wait_for(lambda: made._mic_until is None)
    assert wait_for(lambda: volume.mics == {"desk": False, "headset": False}) and mic_on_sounds(made) == []
    assert wait_for(lambda: "turned back on by hand, so Nova's mute of it is over" in caplog.text)


def test_unmuting_by_voice_turns_the_microphone_for_calls_back_on_too(brain, make, pc):
    made = pressable(brain, make)
    volume = with_a_headset_for_calls(made)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    assert wait_for(lambda: volume.mics["headset"] is True)
    ask_computer(brain, "computer-2", action="mic", mute=False)
    assert volume.mics == {"desk": False, "headset": False} and not os.path.exists(satellite.MIC_MUTE_FILE)


def test_a_volume_which_couldnt_be_reached_as_nova_started_still_ends_a_saved_hour(brain, make, pc, monkeypatch):
    # Started before the computer's sound was up: the last Nova's mute is still read, the hello
    # still says there's a volume, and the microphone comes back on once the computer answers.
    from tests.test_pc_volume import FakeCoreAudio, FakeEndpoint
    from voice_assistant import pc_volume

    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.02)
    microphone, tries = FakeEndpoint(muted=True), []

    def not_yet():
        tries.append(1)
        if len(tries) < 3:
            raise OSError("the audio service isn't up yet")
        return FakeCoreAudio(FakeEndpoint(), microphone)

    monkeypatch.setattr(satellite, "SystemVolume", lambda: pc_volume.SystemVolume(not_yet))
    storage.save_json(satellite.MIC_MUTE_FILE, {"until": time.time() - 5, "devices": ["desk"]})
    made = pressable(brain, make)
    assert made.system_volume is not None and brain.hellos[-1]["system_volume"] is True
    assert wait_for(lambda: microphone._muted is False)
    assert wait_for(lambda: not os.path.exists(satellite.MIC_MUTE_FILE))
    assert wait_for(lambda: len(mic_on_sounds(made)) == 1)
    # And "mute the mic" works, with nothing restarted.
    assert ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)["muted"] is True


def test_the_system_volume_is_closed_with_the_satellite(brain, make, pc):
    made = pressable(brain, make)
    volume = made.system_volume
    made.stop()
    assert wait_for(lambda: made.exited)
    assert volume.closed


# Nova's orb on the PC's screen - see voice_assistant/screen_orb.py

class FakeScreenOrb:
    """
    Stands in for ScreenOrb, keeping what it was asked to show, and when, and to configure -
    available unless a test says not.
    """

    available = True
    made = []

    def __init__(self):
        self.shown = []
        self.shown_at = []
        self.configured = []
        self.closed = False
        FakeScreenOrb.made.append(self)

    def show(self, state):
        self.shown_at.append(time.monotonic())
        self.shown.append(state)

    def configure(self, on, place, size):
        self.configured.append((on, place, size))

    def close(self):
        self.closed = True


class UnavailableScreenOrb(FakeScreenOrb):
    available = False


@pytest.fixture
def orbs(monkeypatch):
    """Has satellites make a fake ScreenOrb, and gives the list of those made."""
    FakeScreenOrb.made = []
    monkeypatch.setattr(satellite, "ScreenOrb", FakeScreenOrb)
    return FakeScreenOrb.made


def say_a_reply(brain, id="reply-1", kind="reply"):
    """The brain starts streaming some words, of a kind - which end with stream_end."""
    brain.say("play_stream", id=id, rate=22050, channels=1, volume=1.0, kind=kind, paused=False)
    brain.say("stream_audio", np.array([1, 2, 3], np.int16).tobytes(), id=id)


def test_a_press_shows_listening_thinking_speaking_then_hides(brain, make, pc, orbs):
    made = pressable(brain, make)
    orb = made.orb
    assert orb is orbs[0]
    made._pressed()
    assert wait_for(lambda: orb.shown == ["listening"])
    brain.say("stop_listening")
    assert wait_for(lambda: orb.shown == ["listening", "thinking"])
    say_a_reply(brain)
    assert wait_for(lambda: orb.shown == ["listening", "thinking", "speaking"])
    brain.say("stream_end", id="reply-1")
    assert wait_for(lambda: orb.shown == ["listening", "thinking", "speaking", "hidden"])
    brain.say("allow", kind="reply")
    # Nothing more to show: the turn's end finds the orb already hidden.
    time.sleep(0.2)
    assert orb.shown == ["listening", "thinking", "speaking", "hidden"]


def test_the_press_chime_and_music_never_show_speaking(brain, make, pc, orbs):
    made = pressable(brain, make)
    orb = made.orb
    made._pressed()
    assert wait_for(lambda: orb.shown == ["listening"])
    # The press's own chime, from the satellite itself, which never reaches the orb.
    assert made.speaker.files() == [os.path.join(made.sounds_folder, "listening.wav")]
    brain.say("stop_listening")
    assert wait_for(lambda: orb.shown == ["listening", "thinking"])

    # Sent while the orb thinks, and not while it listens, which outranks speaking and
    # would hide them: a sound which counted as Nova's words would show speaking now, and
    # end the thinking. An announcement's chime is a sound; music is a stream, but not words.
    brain.say("play_sound", id="chime-1", name="listening.wav", volume=1.0, kind="announcement")
    say_a_reply(brain, id="music-1", kind="music")
    brain.say("stream_end", id="music-1")
    assert wait_for(lambda: {message["id"] for message in brain.messages("played")} == {"chime-1", "music-1"})
    assert orb.shown == ["listening", "thinking"]

    brain.say("allow", kind="announcement")
    assert wait_for(lambda: orb.shown == ["listening", "thinking", "hidden"])
    time.sleep(0.2)
    assert orb.shown == ["listening", "thinking", "hidden"]


def test_a_chime_and_music_with_no_press_show_nothing(brain, make, pc, orbs):
    made = pressable(brain, make)
    orb = made.orb
    brain.say("play_sound", id="chime-1", name="listening.wav", volume=1.0, kind="announcement")
    say_a_reply(brain, id="music-1", kind="music")
    assert wait_for(lambda: len(made.speaker.playing) == 2 and made.speaker.streams()[0].pieces)
    # Played out, as they would be - each reported to the brain once it has.
    for playback in made.speaker.playing:
        playback.finish()
    assert wait_for(lambda: {message["id"] for message in brain.messages("played")} == {"chime-1", "music-1"})
    assert orb.shown == []


def test_a_spoken_announcement_shows_speaking(brain, make, pc, orbs):
    made = pressable(brain, make)
    orb = made.orb
    say_a_reply(brain, id="announcement-1", kind="announcement")
    assert wait_for(lambda: orb.shown == ["speaking"])
    brain.say("stream_end", id="announcement-1")
    assert wait_for(lambda: orb.shown == ["speaking", "hidden"])


def test_a_spoken_stream_refused_at_once_neither_speaks_nor_ends_thinking(brain, make, pc, orbs):
    # A press silences announcements until the brain's allow, so one sent while Nova works
    # on the press is over before it starts - as is any stream while the speaker can't
    # open. No words have come, so the orb thinks on.
    made = pressable(brain, make)
    orb = made.orb
    made._pressed()
    assert wait_for(lambda: orb.shown == ["listening"])
    brain.say("stop_listening")
    assert wait_for(lambda: orb.shown == ["listening", "thinking"])
    say_a_reply(brain, id="announcement-1", kind="announcement")
    assert wait_for(lambda: [message["id"] for message in brain.messages("played")] == ["announcement-1"])
    assert orb.shown == ["listening", "thinking"]
    brain.say("allow", kind="announcement")
    assert wait_for(lambda: orb.shown == ["listening", "thinking", "hidden"])


def test_the_orb_stops_speaking_before_the_brain_hears_the_reply_has_played(brain, make, pc, orbs):
    # The brain answers "played" with whatever comes next, so the orb must already be told.
    made = pressable(brain, make)
    orb = made.orb
    seen = []
    send = made.link.send

    def send_noting_the_orb(message_type, *args, **fields):
        if message_type == "played":
            seen.append(list(orb.shown))
        return send(message_type, *args, **fields)

    made.link.send = send_noting_the_orb
    say_a_reply(brain)
    assert wait_for(lambda: orb.shown == ["speaking"])
    brain.say("stream_end", id="reply-1")
    assert wait_for(lambda: seen)
    assert seen == [["speaking", "hidden"]]


def test_a_press_over_a_reply_goes_from_speaking_to_listening_without_a_blink(brain, make, pc, orbs):
    made = pressable(brain, make)
    orb = made.orb
    say_a_reply(brain)
    assert wait_for(lambda: orb.shown == ["speaking"])
    made._pressed()
    assert wait_for(lambda: orb.shown[-1] == "listening")
    # The reply, stopped by the press, has ended by now, and changes nothing more.
    assert wait_for(lambda: [message["stopped"] for message in brain.messages("played")] == [True])
    time.sleep(0.1)
    # The reply's end is told from its own thread once the press has let go of _waking, and
    # the listening from the main loop just after, so either may come first. Listening
    # outranks speaking, so the orb goes straight to it; or it is hidden for the moment
    # between, which the ScreenOrb's linger covers, so nothing blinks.
    assert orb.shown in (["speaking", "listening"], ["speaking", "hidden", "listening"])
    if orb.shown[1] == "hidden":
        assert orb.shown_at[2] - orb.shown_at[1] < LINGER


def test_a_follow_up_shows_listening(brain, make, pc, orbs):
    made = pressable(brain, make)
    orb = made.orb
    made._pressed()
    assert wait_for(lambda: orb.shown == ["listening"])
    brain.say("stop_listening")
    say_a_reply(brain)
    brain.say("stream_end", id="reply-1")
    assert wait_for(lambda: orb.shown == ["listening", "thinking", "speaking", "hidden"])
    assert wait_for(lambda: made._recording is None)

    # Nova asks a question, and the answer is heard.
    brain.say("listen", recording="listen-1")
    assert wait_for(lambda: orb.shown[-1] == "listening")
    assert orb.shown == ["listening", "thinking", "speaking", "hidden", "listening"]
    brain.say("stop_listening", recording="listen-1")
    assert wait_for(lambda: orb.shown[-1] == "thinking")


def test_a_second_press_shows_thinking(brain, make, pc, orbs):
    made = pressable(brain, make)
    orb = made.orb
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    made._pressed()
    assert wait_for(lambda: orb.shown == ["listening", "thinking"])
    assert wait_for(lambda: made._recording is None)
    # The recording's end, which the main loop sees later, doesn't change it.
    time.sleep(0.1)
    assert orb.shown == ["listening", "thinking"]


def test_a_recording_which_reaches_its_limit_shows_thinking(brain, make, pc, orbs):
    made = pressable(brain, make)
    orb = made.orb
    made.longest_request = 1
    made._pressed()
    assert wait_for(lambda: brain.messages("audio_end"))
    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "limit"}]
    assert wait_for(lambda: made._recording is None)
    assert orb.shown == ["listening", "thinking"]


def test_a_turn_with_nothing_to_say_does_not_leave_the_orb_thinking(brain, make, pc, orbs):
    # The brain ends such a turn with an allow straight after its stop_listening, on the
    # same thread - which can come before the main loop has even seen the recording is over.
    # So the recording's end is told where it's set, not once the main loop notices.
    made = pressable(brain, make)
    orb = made.orb
    holding, blocked, let_go = threading.Event(), threading.Event(), threading.Event()
    listen = made.microphone.listen

    def listen_holding(start=None):
        reader = listen(start)
        read = reader.read

        def read_holding(count, until=None):
            audio = read(count, until)
            if holding.is_set():
                blocked.set()
                let_go.wait(5)
            return audio

        reader.read = read_holding
        return reader

    made.microphone.listen = listen_holding
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    holding.set()
    try:
        # The main loop is now stuck, with the recording set but not yet seen to be over.
        assert blocked.wait(5)
        brain.say("stop_listening")
        brain.say("allow", kind="reply")
        assert wait_for(lambda: orb.shown == ["listening", "thinking", "hidden"])
    finally:
        let_go.set()
    assert wait_for(lambda: made._recording is None and not made.microphone.holds)
    time.sleep(0.1)
    assert orb.shown == ["listening", "thinking", "hidden"]


def test_the_screen_orb_setting_reaches_the_orb(brain, make, pc, orbs, caplog):
    made = pressable(brain, make)
    with caplog.at_level("WARNING", logger="satellite"):
        brain.say("state", volumes={}, muted=False, screen_orb={"on": False, "place": "top left", "size": "small"})
        assert wait_for(lambda: made.orb.configured == [(False, "top left", "small")])
        assert not [record for record in caplog.records if "screen_orb" in record.getMessage()]

        # One which makes no sense is refused, and said once however often the brain repeats it.
        for muted in (True, False, True):
            brain.say("state", volumes={}, muted=muted, screen_orb={"on": True, "place": "middle", "size": "small"})
            assert wait_for(lambda: made.state.muted is muted)

    assert made.orb.configured == [(False, "top left", "small")]
    said = [record.getMessage() for record in caplog.records if "screen_orb" in record.getMessage()]
    assert len(said) == 1 and "middle" in said[0]


@pytest.mark.parametrize("sent", [{"screen_orb": "on"}, {"screen_orb": None}, {"screen_orb": []}, {"screen_orb": {}},
                                  {"screen_orb": {"on": "yes", "place": "top left", "size": "small"}},
                                  {"screen_orb": {"on": 1, "place": "top left", "size": "small"}},
                                  {"screen_orb": {"on": True, "place": "top left"}},
                                  {"screen_orb": {"on": True, "place": "top left", "size": "huge"}},
                                  {"screen_orb": {"on": True, "place": "top left", "size": ["small"]}},
                                  {"screen_orb": {"on": True, "place": 3, "size": "small"}},
                                  {}],
                         ids=["text", "null", "list", "empty", "text_on", "number_on", "no_size", "bad_size",
                              "list_size", "number_place", "none"])
def test_a_screen_orb_setting_which_makes_no_sense_is_ignored(brain, make, pc, orbs, sent):
    made = pressable(brain, make)
    brain.say("state", volumes={}, muted=True, **sent)
    assert wait_for(lambda: made.state.muted is True)
    assert made.orb.configured == []
    # And a good one afterwards still counts, so the bad one didn't wedge the state.
    brain.say("state", volumes={}, muted=False, screen_orb={"on": True, "place": "top right", "size": "large"})
    assert wait_for(lambda: made.orb.configured == [(True, "top right", "large")])


def test_losing_the_brain_hides_the_orb(brain, make, pc, orbs):
    made = pressable(brain, make)
    orb = made.orb
    made._pressed()
    assert wait_for(lambda: orb.shown == ["listening"])
    brain.drop()
    assert wait_for(lambda: orb.shown == ["listening", "hidden"])
    # The recording which was being sent ends too, and has nothing more to say.
    assert wait_for(lambda: made._recording is None)
    time.sleep(0.1)
    assert orb.shown == ["listening", "hidden"]


def test_losing_the_brain_while_nova_thinks_or_speaks_hides_the_orb(brain, make, pc, orbs):
    made = pressable(brain, make)
    orb = made.orb
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")
    say_a_reply(brain)
    assert wait_for(lambda: orb.shown == ["listening", "thinking", "speaking"])
    brain.drop()
    assert wait_for(lambda: orb.shown[-1] == "hidden")
    time.sleep(0.1)
    assert orb.shown == ["listening", "thinking", "speaking", "hidden"]


def test_no_orb_on_a_wake_word_satellite_or_off_windows(brain, make, pc, orbs, monkeypatch):
    # The wake word, on Windows: not the PC, which is pressed.
    made = make(start=False)
    assert made.wake is not None and made.orb is None and orbs == []
    # Pressed, but not on Windows.
    monkeypatch.setattr(satellite, "_on_windows", lambda: False)
    made = make(start=False, satellite={"trigger": "push_to_talk"})
    assert made.wake is None and made.orb is None and orbs == []
    # And on Windows, pressed, it has one.
    monkeypatch.setattr(satellite, "_on_windows", lambda: True)
    made = make(start=False, satellite={"trigger": "push_to_talk"})
    assert made.orb is orbs[0] and len(orbs) == 1


def test_a_wake_word_satellite_ignores_the_screen_orb_setting(brain, make, pc, orbs, caplog):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    with caplog.at_level("WARNING", logger="satellite"):
        brain.say("state", volumes={}, muted=True, screen_orb={"on": True, "place": "middle", "size": "small"})
        assert wait_for(lambda: made.wake.muted is True)
        brain.say("state", volumes={}, muted=False, screen_orb={"on": True, "place": "middle", "size": "small"})
        assert wait_for(lambda: made.wake.muted is False)
    assert not [record for record in caplog.records if "screen_orb" in record.getMessage()]
    # Its recordings go as ever, with nothing to show them on.
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")


def test_an_unavailable_orb_changes_nothing(brain, make, pc, monkeypatch):
    FakeScreenOrb.made = []
    monkeypatch.setattr(satellite, "ScreenOrb", UnavailableScreenOrb)
    made = pressable(brain, make)
    (orb,) = FakeScreenOrb.made
    assert made.orb is None

    brain.say("state", volumes={}, muted=False, screen_orb={"on": True, "place": "top left", "size": "small"})
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("stop_listening")
    say_a_reply(brain)
    assert wait_for(lambda: made.speaker.streams() and made.speaker.streams()[0].pieces)
    brain.say("stream_end", id="reply-1")
    assert wait_for(lambda: brain.messages("played"))
    assert not brain.messages("played")[0]["stopped"]
    brain.say("allow", kind="reply")
    assert wait_for(lambda: made._recording is None)
    assert orb.shown == [] and orb.configured == []


def test_the_orb_is_closed_with_the_satellite(brain, make, pc, orbs):
    made = pressable(brain, make)
    orb = made.orb
    made._pressed()
    assert wait_for(lambda: orb.shown == ["listening"])
    made.stop()
    assert wait_for(lambda: made.exited)
    assert orb.closed
    # Given up on part way, the recording leaves nothing showing.
    assert orb.shown[-1] == "hidden"


class FakeWindowsHello:
    """Stands in for WindowsHello: says whether it's available, and keeps what it's asked and cancelled."""

    available = True
    made = []

    def __init__(self):
        self.asked = []
        self.cancelled = []
        self.closed = False
        self.answer = True
        FakeWindowsHello.made.append(self)

    def ask(self, id, description):
        self.asked.append((id, description))
        return self.answer

    def cancel(self, id):
        self.cancelled.append(id)

    def withdrawn(self, id):
        return id in self.cancelled

    def close(self):
        self.closed = True


class NoWindowsHello(FakeWindowsHello):
    available = False


@pytest.fixture
def hello(monkeypatch, pc):
    """Has satellites take this for Windows with Hello, and gives the list of the fakes made."""
    FakeWindowsHello.made = []
    monkeypatch.setattr(satellite, "WindowsHello", FakeWindowsHello)
    return FakeWindowsHello.made


def test_the_hello_says_approves_with_hello_only(brain, make, monkeypatch, pc):
    FakeWindowsHello.made = []
    monkeypatch.setattr(satellite, "WindowsHello", NoWindowsHello)
    made = pressable(brain, make)
    assert brain.hellos[-1]["approves"] is False and made.hello is None
    made.stop()
    assert wait_for(lambda: made.exited)

    monkeypatch.setattr(satellite, "WindowsHello", FakeWindowsHello)
    made = pressable(brain, make)
    assert brain.hellos[-1]["approves"] is True and made.hello is FakeWindowsHello.made[-1]
    made.stop()
    assert wait_for(lambda: made.exited)
    assert FakeWindowsHello.made[-1].closed

    # Not on Windows: no Hello is even looked for.
    FakeWindowsHello.made = []
    monkeypatch.setattr(satellite, "_on_windows", lambda: False)
    pressable(brain, make)
    assert brain.hellos[-1]["approves"] is False and FakeWindowsHello.made == []


def test_an_approval_is_asked_and_answered(brain, make, hello):
    made = pressable(brain, make)
    brain.say("approval", id="approval-1", description="Remove 'Dentist', Tue 25 Nov 10:00")
    assert wait_for(lambda: brain.messages("approval_answer"))
    assert made.hello.asked == [("approval-1", "Remove 'Dentist', Tue 25 Nov 10:00")]
    assert [{key: answer[key] for key in ("id", "approved")} for answer in brain.messages("approval_answer")] == \
        [{"id": "approval-1", "approved": True}]

    # The same approval again is never asked or answered twice.
    brain.say("approval", id="approval-1", description="Remove 'Dentist', Tue 25 Nov 10:00")
    made.hello.answer = False
    brain.say("approval", id="approval-2", description="Remove 'Gym'")
    assert wait_for(lambda: len(brain.messages("approval_answer")) == 2)
    time.sleep(0.2)
    assert [answer["id"] for answer in brain.messages("approval_answer")] == ["approval-1", "approval-2"]
    assert brain.messages("approval_answer")[1]["approved"] is False
    assert made.hello.asked == [("approval-1", "Remove 'Dentist', Tue 25 Nov 10:00"), ("approval-2", "Remove 'Gym'")]


def test_no_answer_from_hello_sends_nothing(brain, make, hello):
    # Hello busy, its reader missing, a fault: nothing is sent, so the brain goes on
    # waiting for the phone rather than taking it as a refusal.
    made = pressable(brain, make)
    made.hello.answer = None
    brain.say("approval", id="approval-1", description="Remove 'Dentist'")
    assert wait_for(lambda: made.hello.asked)
    time.sleep(0.2)
    assert brain.messages("approval_answer") == []
    made.hello.answer = False
    brain.say("approval", id="approval-2", description="Remove 'Gym'")
    assert wait_for(lambda: brain.messages("approval_answer"))
    time.sleep(0.2)
    assert [(answer["id"], answer["approved"]) for answer in brain.messages("approval_answer")] == \
        [("approval-2", False)]


def test_withdraw_cancels(brain, make, hello):
    made = pressable(brain, make)
    brain.say("approval_withdraw", id="approval-1")
    assert wait_for(lambda: made.hello.cancelled == ["approval-1"])
    # Its approval arriving after is answered with nothing: the brain has stopped waiting.
    brain.say("approval", id="approval-1", description="Remove 'Dentist'")
    brain.say("approval", id="approval-2", description="Remove 'Gym'")
    assert wait_for(lambda: brain.messages("approval_answer"))
    time.sleep(0.2)
    assert [answer["id"] for answer in brain.messages("approval_answer")] == ["approval-2"]


def test_no_hello_answers_nothing(brain, make, monkeypatch, pc, caplog):
    monkeypatch.setattr(satellite, "WindowsHello", NoWindowsHello)
    made = pressable(brain, make)
    with caplog.at_level(logging.WARNING, logger=satellite.__name__):
        brain.say("approval", id="approval-1", description="Remove 'Dentist'")
        brain.say("approval_withdraw", id="approval-1")
        assert wait_for(lambda: "approval" in caplog.text)
    time.sleep(0.2)
    assert brain.messages("approval_answer") == [] and made.hello is None
    assert len([record for record in caplog.records if "approval" in record.getMessage()]) == 1


def test_an_approval_without_an_id_answers_nothing(brain, make, hello, caplog):
    made = pressable(brain, make)
    with caplog.at_level(logging.WARNING, logger=satellite.__name__):
        brain.say("approval", description="Remove 'Dentist'")
        assert wait_for(lambda: "approval" in caplog.text)
    time.sleep(0.2)
    assert brain.messages("approval_answer") == [] and made.hello.asked == []


# Nova's tray icon, its menu and its shortcut - see voice_assistant/tray.py

class FakeTray:
    """
    Stands in for Tray, keeping what it was told. Like the real one it reads the state as soon
    as it exists, so a satellite which makes it before it has the state to give fails here.
    """

    available = True
    made = []

    def __init__(self, read_state, on_choice, on_shortcut, on_taken, icons, icon_files=None):
        self.read_state = read_state
        self.on_choice = on_choice
        self.on_shortcut = on_shortcut
        self.on_taken = on_taken
        self.icons = icons
        self.icon_files = icon_files
        self.shortcuts = []
        self.changes = []
        self.closes = 0
        self.first_state = read_state(False)
        FakeTray.made.append(self)

    def changed(self):
        self.changes.append(time.monotonic())

    def set_shortcut(self, shortcut):
        self.shortcuts.append(shortcut)

    def close(self):
        self.closes += 1


class UnavailableTray(FakeTray):
    available = False


def tray_pressable(brain, make, **sections):
    """A push-to-talk satellite with a fake tray, which has reached the brain."""
    made = pressable(brain, make, tray=FakeTray, **sections)
    assert made.tray is not None
    return made


def app_warnings(caplog, field):
    return [record for record in caplog.records if f"app {field}" in record.getMessage()]


def test_the_tray_is_made_with_the_icons_and_reads_the_state_as_it_is_made(brain, make):
    made = tray_pressable(brain, make)
    assert made.tray.icons == satellite.ICONS_FOLDER and made.tray.icon_files is None
    assert os.path.isfile(os.path.join(made.tray.icons, "nova.ico"))
    assert made.tray.first_state.mac is False
    assert made.tray.on_shortcut == made._pressed and made.tray.on_choice == made._menu_chosen
    # Read before the brain was reached, with nothing known yet.
    assert made.tray.first_state.connected is False and made.tray.first_state.playing is None


def test_an_unavailable_tray_is_dropped(brain, make):
    made = pressable(brain, make, tray=UnavailableTray)
    assert made.tray is None


def test_a_wake_word_satellite_makes_no_tray(brain, make):
    FakeTray.made = []
    made = make(tray=FakeTray)
    assert wait_for(lambda: connected(made))
    assert made.tray is None and FakeTray.made == []


def test_a_push_to_talk_satellite_off_windows_makes_none_unless_given_one(brain, make):
    made = pressable(brain, make)
    assert made.tray is None


def test_the_tray_is_told_when_the_brain_is_reached_and_lost(brain, make):
    made = tray_pressable(brain, make)
    tray = made.tray
    assert wait_for(lambda: tray.changes)
    assert made._app_state().connected is True
    told = len(tray.changes)
    brain.drop()
    assert wait_for(lambda: len(tray.changes) > told)
    assert made._app_state().connected is False


def test_the_tray_is_told_why_the_brain_cant_be_reached(brain, make, monkeypatch):
    # It was told only of a connection made or lost, so one which was never made told it nothing.
    brain.up = False
    made = make(satellite={"trigger": "push_to_talk"}, tray=FakeTray)
    tray = made.tray
    assert wait_for(lambda: made._app_state().reason == "no_answer" and tray.changes)
    assert made._app_state().connected is False
    # Reached, nothing is wrong (once the page's address is known); lost, it's not connected and no
    # more is known until a try fails.
    brain.up = True
    assert wait_for(lambda: connected(made))
    brain.say("state", volumes={}, muted=False, app={"page": "https://nova.example"})
    assert wait_for(lambda: made._app_state().reason is None)
    told = len(tray.changes)
    brain.drop()
    assert wait_for(lambda: made._app_state().reason == "no_answer" and len(tray.changes) > told)


def test_the_tray_is_told_of_a_password_the_brain_turned_away(brain, make, monkeypatch):
    monkeypatch.setenv("NOVA_BACKEND_TOKEN", "not-the-password-the-brain-has")
    made = make(satellite={"trigger": "push_to_talk"}, tray=FakeTray)
    assert wait_for(lambda: made._app_state().reason == "password" and made.tray.changes)


def test_now_playing_sets_playing_even_without_media_controls(brain, make):
    made = tray_pressable(brain, make)
    assert made.media is None
    assert made._app_state().playing is None
    for state, playing in (("playing", True), ("paused", False), ("playing", True), ("stopped", False)):
        told = len(made.tray.changes)
        brain.say("now_playing", state=state)
        assert wait_for(lambda: made._app_state().playing is playing and len(made.tray.changes) > told)


def test_the_state_says_whether_there_are_media_controls(brain, make, windows):
    made = tray_pressable(brain, make)
    assert made.media is not None and made._app_state().music is True


def test_the_state_says_there_is_no_music_without_media_controls(brain, make):
    # The brain drops Play / Pause and Next from a satellite without them, so the menu greys them.
    made = tray_pressable(brain, make)
    assert made.media is None and made._app_state().music is False


def test_a_now_playing_which_makes_no_sense_leaves_playing_alone(brain, make):
    made = tray_pressable(brain, make)
    brain.say("now_playing", state="playing")
    assert wait_for(lambda: made._app_state().playing is True)
    brain.say("now_playing", state="rewinding")
    brain.say("state", volumes={}, muted=False)
    assert wait_for(lambda: made.state.muted is False)
    assert made._app_state().playing is True


def test_the_state_is_muted_while_windows_microphone_is(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "SystemVolume", MutedMicVolume)
    made = tray_pressable(brain, make)
    assert made._app_state().mic_muted is True
    made.system_volume.mic_muted = False
    assert made._app_state(True).mic_muted is False


def test_the_state_is_not_muted_while_windows_microphone_is_on(brain, make, pc):
    made = tray_pressable(brain, make)
    assert made._app_state().mic_muted is False


def test_a_press_holding_the_microphone_open_still_counts_as_muted(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "SystemVolume", MutedMicVolume)
    made = tray_pressable(brain, make)
    made._pressed()
    assert wait_for(lambda: made._mic_held_open)
    # On for the turn, and muted again at its end.
    assert made.system_volume.mic_muted is False
    assert made._app_state().mic_muted is True
    assert made._app_state(True).mic_muted is True
    brain.say("stop_listening")
    brain.say("allow", kind="reply")
    assert wait_for(lambda: not made._mic_held_open)
    assert made._app_state().mic_muted is True
    assert made.system_volume.mic_muted is True


def test_the_state_stays_muted_while_the_microphone_is_being_muted_again(brain, make, pc, monkeypatch):
    # A tray refresh while Windows is asked to mute it again must not draw "ready": nothing
    # after would put it right, as the icon was last told muted all along.
    monkeypatch.setattr(satellite, "SystemVolume", MutedMicVolume)
    made = tray_pressable(brain, make)
    made._pressed()
    assert wait_for(lambda: made._mic_held_open)
    volume = made.system_volume
    inside, release = threading.Event(), threading.Event()
    mute = volume.mute_microphone

    def slow_mute(muted, device=None):
        inside.set()
        release.wait(5)
        return mute(muted, device)

    volume.mute_microphone = slow_mute
    again = threading.Thread(target=made._mute_mic_again, daemon=True)
    again.start()
    try:
        assert inside.wait(5)
        assert made._app_state().mic_muted is True
    finally:
        release.set()
        again.join(5)
    assert made._app_state().mic_muted is True and not made._mic_held_open


def test_the_watch_tells_the_tray_on_every_look(brain, make, pc, monkeypatch):
    # The tray skips a look it already shows, so telling it each time heals any change missed.
    monkeypatch.setattr(satellite, "MIC_WATCH", 0.02)
    made = tray_pressable(brain, make)
    assert wait_for(lambda: made.tray.changes)
    told = len(made.tray.changes)
    assert wait_for(lambda: len(made.tray.changes) >= told + 3)
    assert made._app_state().mic_muted is False


def test_the_watch_backs_off_after_a_failed_look(brain, make, pc, monkeypatch):
    # A stuck volume thread mustn't have the lock held most of the time: after a look which
    # failed, the next is MIC_LOOK_EVERY away, until one succeeds.
    monkeypatch.setattr(satellite, "MIC_WATCH", 0.02)
    monkeypatch.setattr(satellite, "MIC_LOOK_EVERY", 0.5)
    made = tray_pressable(brain, make)
    looks = []
    volume = made.system_volume

    def look():
        looks.append(time.monotonic())
        if volume.mic_fail:
            raise TimeoutError("stuck")
        return volume.mic_muted

    # Failing before the look is swapped in, so every look counted here fails.
    volume.mic_fail = True
    volume.microphone_muted = look
    assert wait_for(lambda: looks)
    failed = len(looks)
    time.sleep(0.3)
    assert len(looks) == failed
    # Once a look succeeds it's back to every MIC_WATCH.
    volume.mic_fail = False
    assert wait_for(lambda: len(looks) >= failed + 6)


def test_a_mute_by_hand_reaches_the_tray_within_the_watch(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MIC_WATCH", 0.02)
    made = tray_pressable(brain, make)
    assert made._app_state().mic_muted is False
    told = len(made.tray.changes)
    made.system_volume.mic_muted = True
    assert wait_for(lambda: made._app_state().mic_muted is True and len(made.tray.changes) > told)
    # And back, the same way.
    told = len(made.tray.changes)
    made.system_volume.mic_muted = False
    assert wait_for(lambda: made._app_state().mic_muted is False and len(made.tray.changes) > told)


def test_a_mute_by_voice_reaches_the_tray_at_once(brain, make, pc, monkeypatch):
    # The watch is far off, so only the mute itself can have told it.
    monkeypatch.setattr(satellite, "MIC_WATCH", 1000)
    made = tray_pressable(brain, make)
    told = len(made.tray.changes)
    assert ask_computer(brain, "m1", action="mic", mute=True)["muted"] is True
    assert made._app_state().mic_muted is True and len(made.tray.changes) > told


def test_the_watch_looks_only_when_there_is_a_tray(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MIC_WATCH", 0.02)
    made = pressable(brain, make)
    assert made.tray is None
    looks = []
    made.system_volume.microphone_muted = lambda: looks.append(1) or False
    time.sleep(0.2)
    assert looks == []


def test_opening_the_menu_looks_at_the_microphone_afresh(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MIC_WATCH", 1000)
    made = tray_pressable(brain, make)
    looks = []
    volume = made.system_volume
    volume.microphone_muted = lambda: looks.append(1) or volume.mic_muted
    volume.mic_muted = True
    # Taken from the last look, which was before it was muted: nothing is asked.
    assert made._app_state().mic_muted is False and looks == []
    told = len(made.tray.changes)
    assert made._app_state(True).mic_muted is True and looks == [1]
    # That look is now what it shows, and the icon is told.
    assert made._app_state().mic_muted is True and looks == [1]
    assert len(made.tray.changes) > told


def test_opening_the_menu_on_a_mac_takes_the_last_look(brain, make, mac, monkeypatch):
    # The Mac's menu opens on the main thread, which a look at the microphone would hold.
    monkeypatch.setattr(satellite, "MIC_WATCH", 1000)
    made = tray_pressable(brain, make)
    looks = []
    volume = made.system_volume
    volume.microphone_muted = lambda: looks.append(1) or volume.mic_muted
    volume.mic_muted = True
    assert made._app_state(True).mic_muted is False and looks == []


def test_the_state_never_waits_on_the_microphone_lock(brain, make, pc, monkeypatch):
    # The lock is held across Windows calls, which can take seconds when its thread is stuck;
    # the tray's thread reads the state, and must stay free to act on a press or a click.
    monkeypatch.setattr(satellite, "SystemVolume", MutedMicVolume)
    made = tray_pressable(brain, make)
    answers = []
    reader = threading.Thread(target=lambda: answers.append(made._app_state().mic_muted), daemon=True)
    with made._mic_lock:
        reader.start()
        reader.join(1)
        answered = bool(answers)
    reader.join(5)
    assert answered and answers == [True]


def test_a_microphone_that_cant_be_read_is_none(brain, make, pc, caplog):
    made = tray_pressable(brain, make)
    made.system_volume.mic_fail = True
    with caplog.at_level(logging.WARNING):
        assert made._app_state(True).mic_muted is None
        assert made._app_state(True).mic_muted is None
    assert made._app_state().mic_muted is None
    # Once, however often it's looked at.
    assert len([record for record in caplog.records if "Couldn't look at whether" in record.getMessage()]) == 1


def test_no_windows_volume_means_the_microphone_is_none(brain, make):
    made = tray_pressable(brain, make)
    assert made.system_volume is None
    assert made._app_state().mic_muted is None and made._app_state(True).mic_muted is None


def test_the_watch_stops_with_the_satellite(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "MIC_WATCH", 0.02)
    made = tray_pressable(brain, make)
    made.stop()
    assert wait_for(lambda: made.exited)
    assert wait_for(lambda: not [thread for thread in threading.enumerate() if thread.name == "tray-mic"])


def test_the_default_shortcut_is_registered_at_the_start(brain, make):
    made = tray_pressable(brain, make)
    assert made.tray.shortcuts == [Shortcut(("ctrl", "alt"), "n")]
    assert made._app_state().shortcut == "Ctrl+Alt+N"


def test_app_from_the_brain_sets_the_shortcut_page_and_minutes(brain, make, pc):
    made = tray_pressable(brain, make)
    assert made._app_state().page is False
    told = len(made.tray.changes)
    brain.say("state", volumes={}, muted=False,
              app={"shortcut": "Ctrl+Shift+F5", "page": "https://nova.example", "mic_mute_minutes": 30})
    assert wait_for(lambda: made._page is not None)
    assert made.tray.shortcuts[-1] == Shortcut(("ctrl", "shift"), "f5")
    assert made._page == "https://nova.example" and made._mic_minutes == 30
    state = made._app_state()
    assert state.shortcut == "Ctrl+Shift+F5" and state.page is True
    assert len(made.tray.changes) > told
    brain.say("state", volumes={}, muted=False, app={"shortcut": " ctrl + alt + n ", "page": "bbc.co.uk"})
    assert wait_for(lambda: made._page == "https://bbc.co.uk")
    assert made.tray.shortcuts[-1] == Shortcut(("ctrl", "alt"), "n")
    assert made._app_state().shortcut == "Ctrl+Alt+N" and made._mic_minutes == 30


def test_one_bad_field_of_app_leaves_the_others_taken(brain, make, caplog):
    made = tray_pressable(brain, make)
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            brain.say("state", volumes={}, muted=False,
                      app={"shortcut": 5, "page": "https://nova.example", "mic_mute_minutes": 30})
        assert wait_for(lambda: made._mic_minutes == 30)
        brain.say("state", volumes={}, muted=False, app={"shortcut": "Ctrl+A+B"})
        brain.say("state", volumes={}, muted=False, app={"mic_mute_minutes": 0, "page": "https://nova.example"})
        brain.say("state", volumes={}, muted=False, app={"mic_mute_minutes": True})
        brain.say("state", volumes={}, muted=False)
        assert wait_for(lambda: len(app_warnings(caplog, "mic_mute_minutes")) == 2)
    assert made._page == "https://nova.example" and made._mic_minutes == 30
    # Left as it was, and logged once for each value.
    assert made.tray.shortcuts == [Shortcut(("ctrl", "alt"), "n")]
    assert made._app_state().shortcut == "Ctrl+Alt+N"
    assert len(app_warnings(caplog, "shortcut")) == 2
    assert app_warnings(caplog, "page") == []


@pytest.mark.parametrize("page", ["file:///c:/x", "javascript:alert(1)", "http://nova.example", "https://a b", 5, ["https://x.y"]])
def test_a_page_which_isnt_a_web_address_is_refused(brain, make, pc, caplog, page):
    made = tray_pressable(brain, make)
    with caplog.at_level(logging.WARNING):
        brain.say("state", volumes={}, muted=False, app={"page": page, "mic_mute_minutes": 45})
        assert wait_for(lambda: made._mic_minutes == 45)
        assert made._page is None and made._app_state().page is False
        assert len(app_warnings(caplog, "page")) == 1
        brain.say("state", volumes={}, muted=False, app={"page": "https://nova.example"})
        assert wait_for(lambda: made._page is not None)
        brain.say("state", volumes={}, muted=False, app={"page": page, "mic_mute_minutes": 46})
        assert wait_for(lambda: made._mic_minutes == 46)
    # Left as it was.
    assert made._page == "https://nova.example" and made._app_state().page is True


def test_an_empty_page_clears_it(brain, make, pc):
    made = tray_pressable(brain, make)
    brain.say("state", volumes={}, muted=False, app={"page": "https://nova.example"})
    assert wait_for(lambda: made._app_state().page)
    brain.say("state", volumes={}, muted=False, app={"page": ""})
    assert wait_for(lambda: not made._app_state().page)
    assert made._page is None


def test_an_empty_shortcut_from_the_brain_means_none(brain, make):
    made = tray_pressable(brain, make)
    brain.say("state", volumes={}, muted=False, app={"shortcut": ""})
    assert wait_for(lambda: made.tray.shortcuts[-1] is None)
    assert made._app_state().shortcut is None


def test_no_app_from_an_old_brain_leaves_the_default_shortcut(brain, make):
    made = tray_pressable(brain, make)
    brain.say("state", volumes={}, muted=False)
    assert wait_for(lambda: made.state.muted is False)
    assert made.tray.shortcuts == [Shortcut(("ctrl", "alt"), "n")]
    assert made._app_state().shortcut == "Ctrl+Alt+N" and made._app_state().page is False


def test_an_app_which_isnt_an_object_is_refused_once(brain, make, caplog):
    made = tray_pressable(brain, make)
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            brain.say("state", volumes={}, muted=False, app="on")
        brain.say("state", volumes={}, muted=False, app={"mic_mute_minutes": 7})
        assert wait_for(lambda: made._mic_minutes == 7)
    assert len(app_warnings(caplog, "app")) == 1


def test_the_shortcut_is_a_press(brain, make):
    made = tray_pressable(brain, make)
    made.tray.on_shortcut()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    assert brain.messages("wake")[0]["pressed"] is True
    assert made.speaker.files() == [os.path.join(made.sounds_folder, "listening.wav")]
    brain.say("stop_listening")


def test_taken_reaches_the_state_and_the_brain(brain, make):
    made = tray_pressable(brain, make)
    assert made._app_state().shortcut == "Ctrl+Alt+N"
    # Said as the brain was reached, so what follows is what changed.
    assert wait_for(lambda: brain.messages("shortcut_taken") == [{"type": "shortcut_taken", "taken": False}])
    told = len(made.tray.changes)
    made.tray.on_taken(True)
    assert made._app_state().shortcut is None
    assert wait_for(lambda: brain.messages("shortcut_taken")[1:] == [{"type": "shortcut_taken", "taken": True}])
    assert len(made.tray.changes) > told
    made.tray.on_taken(False)
    assert made._app_state().shortcut == "Ctrl+Alt+N"
    assert wait_for(lambda: [message["taken"] for message in brain.messages("shortcut_taken")] == [False, True, False])


def test_taken_said_again_is_not_sent_again(brain, make):
    made = tray_pressable(brain, make)
    assert wait_for(lambda: brain.messages("shortcut_taken"))
    made.tray.on_taken(True)
    made.tray.on_taken(True)
    assert wait_for(lambda: len(brain.messages("shortcut_taken")) == 2)
    time.sleep(0.1)
    # The one from connecting, and the one change.
    assert [message["taken"] for message in brain.messages("shortcut_taken")] == [False, True]


def test_taken_is_told_to_the_brain_again_on_each_connection(brain, make):
    made = tray_pressable(brain, make)
    # Whether taken or not: the first connection says it is not.
    assert wait_for(lambda: brain.messages("shortcut_taken") == [{"type": "shortcut_taken", "taken": False}])
    made.tray.on_taken(True)
    assert wait_for(lambda: len(brain.messages("shortcut_taken")) == 2)
    # The brain goes, and comes back as a new one which has heard nothing.
    brain.received.clear()
    brain.sockets[-1].shutdown(socket.SHUT_RDWR)
    assert wait_for(lambda: len(brain.hellos) == 2 and connected(made))
    assert wait_for(lambda: brain.messages("shortcut_taken") == [{"type": "shortcut_taken", "taken": True}])


def test_taken_reaches_the_brain_in_the_order_it_changed(brain, make, monkeypatch):
    # A connection's tell, on the link's thread, read the old value and is slow to send it;
    # the tray's change meanwhile must not reach the brain first, or the old one would stand.
    made = tray_pressable(brain, make)
    assert wait_for(lambda: brain.messages("shortcut_taken"))
    sent, entered, release = [], threading.Event(), threading.Event()
    sending = made.link.send

    def slow_send(kind, *args, **fields):
        if kind == "shortcut_taken" and not entered.is_set():
            entered.set()
            release.wait(5)
        if kind == "shortcut_taken":
            sent.append(fields["taken"])
        return sending(kind, *args, **fields)

    monkeypatch.setattr(made.link, "send", slow_send)
    connecting = threading.Thread(target=made._tell_brain_shortcut_taken, daemon=True)
    connecting.start()
    assert entered.wait(5)
    changing = threading.Thread(target=made.tray.on_taken, args=(True,), daemon=True)
    changing.start()
    time.sleep(0.1)
    release.set()
    connecting.join(5)
    changing.join(5)
    assert sent == [False, True]


def test_a_satellite_with_no_tray_says_nothing_of_the_shortcut(brain, make):
    made = pressable(brain, make)
    brain.say("state", volumes={}, muted=False, app={"shortcut": "Ctrl+Alt+M"})
    assert wait_for(lambda: made._app_state().shortcut == "Ctrl+Alt+M")
    assert brain.messages("shortcut_taken") == []


def test_at_logon_follows_the_mark(brain, make, tmp_path, monkeypatch):
    mark = tmp_path / "no_logon_start"
    monkeypatch.setattr(satellite, "NO_LOGON_MARK", str(mark))
    made = tray_pressable(brain, make)
    assert made._app_state().at_logon is True
    mark.write_text("")
    assert made._app_state().at_logon is False
    mark.unlink()
    assert made._app_state().at_logon is True


# What each item of the tray's menu does

def media_sent(brain):
    return [message["action"] for message in brain.messages("media")]


def test_listen_is_a_press(brain, make):
    made = tray_pressable(brain, make)
    made.tray.on_choice("listen")
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    assert brain.messages("wake")[0]["pressed"] is True
    brain.say("stop_listening")


@pytest.mark.parametrize("state,action", [("playing", "pause"), ("paused", "play"), ("stopped", "play")])
def test_play_pause_sends_pause_while_playing_and_play_otherwise(brain, make, state, action):
    made = tray_pressable(brain, make)
    brain.say("now_playing", state=state)
    assert wait_for(lambda: made._music_playing is (state == "playing"))
    made.tray.on_choice("play_pause")
    assert wait_for(lambda: media_sent(brain))
    assert brain.messages("media") == [{"type": "media", "action": action}]


def test_play_pause_sends_play_when_the_brain_never_said(brain, make):
    made = tray_pressable(brain, make)
    assert made._music_playing is None
    made.tray.on_choice("play_pause")
    assert wait_for(lambda: media_sent(brain))
    assert media_sent(brain) == ["play"]


def test_next_sends_next(brain, make):
    made = tray_pressable(brain, make)
    made.tray.on_choice("next")
    assert wait_for(lambda: media_sent(brain))
    assert brain.messages("media") == [{"type": "media", "action": "next"}]


def test_losing_the_brain_forgets_what_was_playing(brain, make):
    made = tray_pressable(brain, make)
    brain.say("now_playing", state="playing")
    assert wait_for(lambda: made._app_state().playing is True)
    brain.drop()
    assert wait_for(lambda: made._app_state().playing is None)


def menu_mic_sounds(made):
    return [os.path.basename(name) for name in made.speaker.files()]


def test_mute_from_the_menu_mutes_windows_microphone_for_the_minutes(brain, make, pc):
    made = tray_pressable(brain, make)
    brain.say("state", volumes={"general": 0.5}, muted=False, app={"mic_mute_minutes": 30})
    assert wait_for(lambda: made._mic_minutes == 30 and made.state.volume("general") == 0.5)
    sent = brain.kinds()
    told = len(made.tray.changes)
    made.tray.on_choice("mute")
    assert made.system_volume.mic_muted is True and made.system_volume.mic_changes == [True]
    assert abs(made._mic_until - (time.time() + 30 * 60)) < 5
    assert made.speaker.files() == [os.path.join(made.sounds_folder, "mic_off.wav")]
    assert made.speaker.playing[0].volume == 0.5
    assert len(made.tray.changes) > told
    # Nothing is sent to the brain, which learns of it as it learns of any change by hand.
    time.sleep(0.1)
    assert brain.kinds() == sent


def test_mute_from_the_menu_works_with_the_brain_away(brain, make, pc):
    made = tray_pressable(brain, make)
    brain.drop()
    assert wait_for(lambda: made._app_state().connected is False)
    made.tray.on_choice("mute")
    assert made.system_volume.mic_muted is True
    assert menu_mic_sounds(made) == ["mic_off.wav"]


def test_unmute_from_the_menu_plays_mic_on_and_ends_the_time(brain, make, pc):
    made = tray_pressable(brain, make)
    made.tray.on_choice("mute")
    assert made._mic_until is not None and os.path.exists(satellite.MIC_MUTE_FILE)
    made.tray.on_choice("mute")
    assert made.system_volume.mic_muted is False and made.system_volume.mic_changes == [True, False]
    assert made._mic_until is None and not os.path.exists(satellite.MIC_MUTE_FILE)
    assert menu_mic_sounds(made) == ["mic_off.wav", "mic_on.wav"]


def test_mute_from_the_menu_which_fails_plays_nothing(brain, make, pc, caplog):
    made = tray_pressable(brain, make)

    def fail(mute):
        raise OSError("no microphone")

    made.system_volume.mute_microphone = fail
    with caplog.at_level(logging.INFO):
        made.tray.on_choice("mute")
    assert made.speaker.files() == [] and made._mic_until is None
    assert "Couldn't change the computer's microphone" in caplog.text


def test_mute_from_the_menu_does_nothing_with_no_microphone_to_reach(brain, make, pc):
    made = tray_pressable(brain, make)
    made.system_volume.mic_fail = True
    assert made._app_state(True).mic_muted is None
    made.tray.on_choice("mute")
    assert made.speaker.files() == [] and made.system_volume.mic_changes == []


def test_settings_opens_the_page_at_satellites(brain, make, pc, monkeypatch):
    made = tray_pressable(brain, make)
    opened = []
    monkeypatch.setattr(made, "_open_in_browser", opened.append)
    brain.say("state", volumes={}, muted=False, app={"page": "https://nova.example"})
    assert wait_for(lambda: made._page is not None)
    made.tray.on_choice("settings")
    assert opened == ["https://nova.example#satellites"]
    brain.say("state", volumes={}, muted=False, app={"page": "https://nova.example/"})
    assert wait_for(lambda: made._page == "https://nova.example/")
    made.tray.on_choice("settings")
    assert opened[1:] == ["https://nova.example/#satellites"]


def test_settings_with_no_address_does_nothing_and_says_so_where_he_would_look(brain, make, monkeypatch, caplog):
    made = tray_pressable(brain, make)
    opened = []
    monkeypatch.setattr(made, "_open_in_browser", opened.append)
    with caplog.at_level(logging.INFO):
        made.tray.on_choice("settings")
    assert opened == []
    # Not at DEBUG, which the log leaves out: the launcher's log says it asked, whatever happened.
    said = [record for record in caplog.records if "no address" in record.getMessage()]
    assert [record.levelno for record in said] == [logging.WARNING]


def test_the_menu_says_why_settings_is_greyed_when_the_brain_has_no_address(brain, make, pc):
    made = tray_pressable(brain, make)
    brain.say("state", volumes={}, muted=False, app={"page": "https://nova.example"})
    assert wait_for(lambda: made._page is not None)
    assert made._app_state().reason is None
    brain.say("state", volumes={}, muted=False, app={"page": ""})
    assert wait_for(lambda: made._page is None)
    assert made._app_state().reason == "no_page"


def test_the_page_is_only_offered_where_it_can_be_opened(brain, make):
    # Here, as where Windows' parts couldn't be loaded, Nova can't open anything.
    made = tray_pressable(brain, make)
    assert made.opens is False
    brain.say("state", volumes={}, muted=False, app={"page": "https://nova.example"})
    assert wait_for(lambda: made._page is not None)
    assert made._app_state().page is False


def test_the_start_menu_ask_does_nothing_where_a_page_cant_be_opened(brain, make, pc, monkeypatch, caplog):
    # Answered all the same, so a second launch of the app isn't told of a failure.
    pc.loads = False
    monkeypatch.setattr(satellite, "PressListener",
                        lambda port, on_press, on_open=None, on_quit=None, on_removal=None:
                        PressListener(0, on_press, on_open, on_quit, on_removal))
    made = tray_pressable(brain, make)
    assert made.opens is False
    brain.say("state", volumes={}, muted=False, app={"page": "https://nova.example"})
    assert wait_for(lambda: made._page is not None)
    assert made._app_state().page is False
    assert wait_for(lambda: made.press_listener is not None and made.press_listener.port)
    port = made.press_listener.port
    with caplog.at_level(logging.INFO):
        with socket.socket() as sock:
            sock.settimeout(5)
            sock.connect(("127.0.0.1", port))
            sock.sendall(f"POST /open HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-Nova-Press: 1\r\n"
                         f"Content-Length: 0\r\n\r\n".encode())
            assert sock.recv(100).startswith(b"HTTP/1.0 204")
        made.tray.on_choice("settings")
        assert wait_for(lambda: len([each for each in caplog.records if "can't open pages" in each.getMessage()]) == 2)
    assert pc.started == []
    assert {each.levelno for each in caplog.records if "can't open pages" in each.getMessage()} == {logging.WARNING}


def test_the_page_is_opened_in_the_browser_and_brought_to_the_front(brain, make, pc):
    made = tray_pressable(brain, make)
    made._open_in_browser("https://nova.example#satellites")
    assert pc.started == ["https://nova.example#satellites"]
    assert wait_for(lambda: pc.fronted == [(frozenset({1}), True)])


def test_a_page_windows_cant_open_is_logged_and_goes_no_further(brain, make, pc, caplog):
    made = tray_pressable(brain, make)

    def refuse(target):
        raise OSError("no browser")

    pc.start = refuse
    made._open_in_browser("https://nova.example#satellites")
    assert "Windows couldn't open it" in caplog.text
    assert pc.fronted == []


def test_the_start_menu_ask_opens_the_page(brain, make, pc, monkeypatch):
    # A second launch of the app posts /open, which the real listener answers.
    monkeypatch.setattr(satellite, "PressListener",
                        lambda port, on_press, on_open=None, on_quit=None, on_removal=None:
                        PressListener(0, on_press, on_open, on_quit, on_removal))
    made = pressable(brain, make)
    opened = []
    monkeypatch.setattr(made, "_open_in_browser", opened.append)
    brain.say("state", volumes={}, muted=False, app={"page": "https://nova.example"})
    assert wait_for(lambda: made._page is not None)
    assert wait_for(lambda: made.press_listener is not None and made.press_listener.port)
    port = made.press_listener.port
    with socket.socket() as sock:
        sock.settimeout(5)
        sock.connect(("127.0.0.1", port))
        sock.sendall(f"POST /open HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nX-Nova-Press: 1\r\n"
                     f"Content-Length: 0\r\n\r\n".encode())
        assert sock.recv(100).startswith(b"HTTP/1.0 204")
    assert opened == ["https://nova.example#satellites"]


def test_start_with_windows_makes_and_removes_the_mark(brain, make, tmp_path, monkeypatch):
    mark = tmp_path / "no_logon_start"
    monkeypatch.setattr(satellite, "NO_LOGON_MARK", str(mark))
    made = tray_pressable(brain, make)
    assert made._app_state().at_logon is True
    told = len(made.tray.changes)
    # Ticked now: choosing it stops Nova starting, which the mark says.
    made.tray.on_choice("at_logon")
    assert mark.exists() and made._app_state().at_logon is False
    assert len(made.tray.changes) > told
    told = len(made.tray.changes)
    made.tray.on_choice("at_logon")
    assert not mark.exists() and made._app_state().at_logon is True
    assert len(made.tray.changes) > told


def test_start_with_windows_which_cant_be_saved_is_logged(brain, make, tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(satellite, "NO_LOGON_MARK", str(tmp_path / "missing folder" / "no_logon_start"))
    made = tray_pressable(brain, make)
    with caplog.at_level(logging.WARNING):
        made.tray.on_choice("at_logon")
    assert "Couldn't change whether Nova starts at sign-in" in caplog.text
    assert made._app_state().at_logon is True


@pytest.mark.parametrize("choice,code", [("restart", 11), ("quit", 10)])
def test_restart_and_quit_stop_with_their_codes(brain, make, choice, code):
    made = tray_pressable(brain, make)
    tray = made.tray
    made.tray.on_choice(choice)
    assert wait_for(lambda: made.exited)
    assert made.exited == [code]
    # Closed at once by the choice, so the icon goes, and again by the clean up.
    assert tray.closes == 2 and made.speaker.closed


def test_an_update_asking_nova_to_end_takes_its_icon_away_and_ends_the_launcher_too(brain, make, caplog):
    # Ended by force, Nova left its icon in the tray, dead, until the pointer passed over it.
    caplog.set_level("INFO")
    made = tray_pressable(brain, make)
    tray = made.tray
    made._end_as_asked()
    # Taken away at once, before the main loop has looked, and again by the clean up.
    assert tray.closes >= 1
    assert wait_for(lambda: made.exited)
    assert made.exited == [satellite.QUIT_CODE] and tray.closes == 2
    assert "Ending, as an update or a deploy asked" in caplog.text


def test_the_echo_canceller_is_closed_last_once_nothing_feeds_it(brain, make, monkeypatch):
    # It was never closed, and its thread held soxr's resampler as Python ended, which
    # nanobind reports in about fifteen lines of "leaked" after "Shut down cleanly".
    closed = []

    class Echo:
        played = None
        ready = unheard = False
        engaged = True

        def close(self):
            closed.append((made.speaker.closed, made.microphone.closed))

    monkeypatch.setattr(satellite, "make_echo_canceller", lambda config, rate, engaged=True: Echo())
    made = make()
    made.stop()
    assert wait_for(lambda: made.exited)
    assert closed == [(True, True)]


def test_quit_tells_the_brain_before_the_connection_closes(brain, make):
    # So the brain doesn't keep the music for a Nova started again within ten minutes.
    made = tray_pressable(brain, make)
    made.tray.on_choice("quit")
    assert wait_for(lambda: made.exited)
    # Read on the stand-in brain's own thread, so it can come a moment after Nova has ended.
    assert wait_for(lambda: brain.messages("quitting"))
    assert brain.messages("quitting") == [{"type": "quitting"}]


def test_macos_ending_the_app_tells_the_brain_too(brain, make):
    made = tray_pressable(brain, make)
    made.quitting()
    made.stop(satellite.QUIT_CODE)
    assert wait_for(lambda: made.exited)
    # Read on the stand-in brain's own thread, so it can come a moment after Nova has ended.
    assert wait_for(lambda: brain.messages("quitting"))
    assert brain.messages("quitting") == [{"type": "quitting"}]


@pytest.mark.parametrize("how", ["the menu's restart", "the brain's restart", "an update's stop", "an update's ask"])
def test_a_stop_which_isnt_quit_doesnt_say_it_is_quitting(brain, make, pc, how):
    # An update's music is kept for its return, and a restart's carries on.
    made = tray_pressable(brain, make)
    stop_as(made, how)
    assert wait_for(lambda: made.exited)
    assert brain.messages("quitting") == []


def test_a_quit_with_no_brain_tells_nothing(brain, make):
    made = tray_pressable(brain, make)
    brain.up = False
    brain.drop()
    assert wait_for(lambda: not connected(made))
    made.tray.on_choice("quit")
    assert wait_for(lambda: made.exited)
    assert brain.messages("quitting") == []


def test_a_stop_after_quit_keeps_the_quit_code(brain, make):
    # On a Mac a SIGTERM stops the satellite with 0 (mac_main.run): arriving after a Quit, it
    # mustn't turn the Quit into a plain exit, which the launcher starts again.
    made = tray_pressable(brain, make)
    made.tray.on_choice("quit")
    made.stop(0)
    assert wait_for(lambda: made.exited)
    assert made.exited == [satellite.QUIT_CODE]


def test_a_quit_after_the_brains_restart_still_quits(brain, make):
    # The brain's restart stops the satellite with 1 between turns; a Quit chosen before then
    # must still end Nova rather than have the launcher start it again.
    made = tray_pressable(brain, make)
    made.stop(1)
    made.tray.on_choice("quit")
    assert wait_for(lambda: made.exited)
    assert made.exited == [satellite.QUIT_CODE]


def test_quit_while_recording_cleans_up_and_exits_with_quit_code(brain, make, pc, tmp_path):
    made = tray_pressable(brain, make)
    made.system_volume.mic_muted = True
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    assert made.system_volume.mic_muted is False
    assert os.path.exists(satellite.RUNNING_MARK)
    made.tray.on_choice("quit")
    assert wait_for(lambda: made.exited)
    assert made.exited == [10]
    # As it was before the press, and nothing left to say the satellite is running.
    assert made.system_volume.mic_muted is True and made.system_volume.closed
    assert not os.path.exists(satellite.RUNNING_MARK)


# Quit during a mute by Nova: nothing would turn the microphone back on once Nova has gone.

def test_quit_ends_a_mute_of_the_microphone_by_nova_with_its_sound(brain, make, pc, caplog):
    caplog.set_level("INFO")
    made = tray_pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    assert made.system_volume.mic_muted is True and os.path.exists(satellite.MIC_MUTE_FILE)
    made.tray.on_choice("quit")
    assert wait_for(lambda: made.exited)
    assert made.exited == [satellite.QUIT_CODE]
    assert made.system_volume.mic_muted is False and made.system_volume.mic_unmutes == 1
    assert not os.path.exists(satellite.MIC_MUTE_FILE)
    assert mic_on_sounds(made) == [os.path.join(made.sounds_folder, "mic_on.wav")]
    assert "Quitting during Nova's mute of the computer's microphone, so it's back on" in caplog.text


def test_novas_removal_ends_a_mute_of_the_microphone_by_nova_as_quit_does(brain, make, pc, caplog):
    # Removed during a mute, Nova left Windows' microphone muted with nothing left to turn it back on.
    caplog.set_level("INFO")
    made = tray_pressable(brain, make)
    tray = made.tray
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    assert made.system_volume.mic_muted is True and os.path.exists(satellite.MIC_MUTE_FILE)
    made._end_for_removal()
    assert wait_for(lambda: made.exited)
    # The launcher ends too, the icon is taken away, and the brain is told as for a Quit.
    assert made.exited == [satellite.QUIT_CODE] and tray.closes == 2
    assert made.system_volume.mic_muted is False and made.system_volume.mic_unmutes == 1
    assert not os.path.exists(satellite.MIC_MUTE_FILE)
    assert "Quitting, as Nova's removal from this computer asked" in caplog.text
    assert "Quitting during Nova's mute of the computer's microphone, so it's back on" in caplog.text


def stop_as(made, how):
    """Stops a satellite in each way which isn't the user's Quit."""
    if how == "the menu's restart":
        made.tray.on_choice("restart")
    elif how == "the brain's restart":
        made.stop(1)
    elif how == "an update's ask":
        # An update's or a deploy's stop on a PC, over the press port, before its hard stop.
        made._end_as_asked()
    else:
        # An update's or a deploy's stop on a Mac, which ends the launcher as Quit does.
        made.stop(satellite.QUIT_CODE)


@pytest.mark.parametrize("how", ["the menu's restart", "the brain's restart", "an update's stop", "an update's ask"])
def test_a_stop_which_isnt_quit_keeps_the_hour_of_a_mute_by_nova(brain, make, pc, how):
    made = tray_pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    until = made._mic_until
    stop_as(made, how)
    assert wait_for(lambda: made.exited)
    assert made.system_volume.mic_muted is True and made.system_volume.mic_unmutes == 0
    assert storage.load_json(satellite.MIC_MUTE_FILE) == {"until": until, "devices": ["desk"]}
    assert mic_on_sounds(made) == []


def test_macos_ending_the_app_ends_a_mute_by_nova_as_quit_does(brain, make, pc):
    # A log out or a shut down: mac_main says so, then stops the satellite with Quit's code.
    made = tray_pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    made.quitting()
    made.stop(satellite.QUIT_CODE)
    assert wait_for(lambda: made.exited)
    assert made.system_volume.mic_muted is False and not os.path.exists(satellite.MIC_MUTE_FILE)
    assert len(mic_on_sounds(made)) == 1


def test_quit_leaves_a_microphone_muted_by_hand_as_it_is(brain, make, pc):
    # Not Nova's mute, so not Nova's to end.
    made = tray_pressable(brain, make)
    made.system_volume.mic_muted = True
    made.tray.on_choice("quit")
    assert wait_for(lambda: made.exited)
    assert made.system_volume.mic_muted is True and made.system_volume.mic_unmutes == 0
    assert mic_on_sounds(made) == []


def test_quit_during_a_press_in_a_mute_by_nova_leaves_the_microphone_on(brain, make, pc):
    made = tray_pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    made._pressed()
    assert wait_for(lambda: made._mic_held_open and len(brain.recordings()) >= 2)
    made.tray.on_choice("quit")
    assert wait_for(lambda: made.exited)
    # The mute is over, whether the turn's end had muted it again before the clean up or not.
    assert made.system_volume.mic_muted is False
    assert not os.path.exists(satellite.MIC_MUTE_FILE)
    assert len(mic_on_sounds(made)) == 1


def test_quit_keeps_a_microphone_which_cant_be_turned_back_on_for_the_next_nova(brain, make, pc, monkeypatch,
                                                                                    caplog):
    # Rather than nothing ever turning it back on: the next Nova does, as it starts.
    made = tray_pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    made.system_volume.mic_fail = True
    made.tray.on_choice("quit")
    assert wait_for(lambda: made.exited)
    assert storage.load_json(satellite.MIC_MUTE_FILE)["devices"] == ["desk"]
    assert "Couldn't turn the computer's microphone back on (OSError)" in caplog.text
    assert mic_on_sounds(made) == []

    monkeypatch.setattr(satellite, "SystemVolume", MutedMicVolume)
    again = pressable(brain, make)
    assert wait_for(lambda: again.system_volume.mic_muted is False)
    assert wait_for(lambda: not os.path.exists(satellite.MIC_MUTE_FILE))
    assert len(mic_on_sounds(again)) == 1


def test_quit_on_a_mac_puts_the_input_volume_back_and_leaves_no_file(brain, make, pc, monkeypatch, tmp_path):
    # The Mac's mute is its input volume at 0, with the level from before in a file of its own.
    from tests.test_mac_volume import FakeOsascript
    from voice_assistant import mac_volume, pc_volume

    osascript, level_file = FakeOsascript(input=60), tmp_path / "mic_level_before_mute.json"
    monkeypatch.setattr(satellite, "SystemVolume", lambda: pc_volume.SystemVolume(
        lambda: mac_volume.MacAudio(run=osascript, level_file=str(level_file))))
    made = tray_pressable(brain, make)
    ask_computer(brain, "computer-1", action="mic", mute=True, minutes=60)
    assert osascript.settings["input volume"] == 0 and level_file.exists()
    made.tray.on_choice("quit")
    assert wait_for(lambda: made.exited)
    assert osascript.settings["input volume"] == 60
    assert not level_file.exists() and not os.path.exists(satellite.MIC_MUTE_FILE)


class WaitingWindowsHello(FakeWindowsHello):
    """Holds each prompt open until closed, which ends it with no, as the real WindowsHello's close does."""

    def __init__(self):
        super().__init__()
        self.waiting = threading.Event()
        self._released = threading.Event()

    def ask(self, id, description):
        self.asked.append((id, description))
        self.waiting.set()
        self._released.wait(5)
        return False

    def close(self):
        self.closed = True
        self._released.set()


def test_quit_while_an_approval_waits_exits_with_the_quit_code_and_sends_no_answer(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "WindowsHello", WaitingWindowsHello)
    made = tray_pressable(brain, make)
    brain.say("approval", id="approval-1", description="Remove 'Dentist'")
    assert wait_for(lambda: made.hello.waiting.is_set())
    made.tray.on_choice("quit")
    assert wait_for(lambda: made.exited)
    assert made.exited == [satellite.QUIT_CODE]
    # Cleaned up: Hello closed, which ends the prompt, and nothing left to say the satellite is running.
    assert made.hello.closed and made.speaker.closed and not os.path.exists(satellite.RUNNING_MARK)
    # The link was stopped before Hello was closed, so the prompt's ending never reaches the brain as an answer.
    time.sleep(0.2)
    assert brain.messages("approval_answer") == []


def test_a_choice_nova_doesnt_know_is_ignored(brain, make, caplog):
    made = tray_pressable(brain, make)
    sent = brain.kinds()
    with caplog.at_level(logging.DEBUG):
        made.tray.on_choice("banana")
    assert len([record for record in caplog.records if "banana" in record.getMessage()]) == 1
    assert made.exited == [] and made.tray.closes == 0 and made.speaker.files() == []
    assert brain.kinds() == sent


def test_a_choice_which_goes_wrong_is_logged_and_never_reaches_the_tray(brain, make, caplog):
    made = tray_pressable(brain, make)

    def broken():
        raise RuntimeError("boom")

    made._pressed = broken
    with caplog.at_level(logging.ERROR):
        # Raises nothing into the tray's thread.
        made.tray.on_choice("listen")
    assert "Menu item listen failed" in caplog.text and "boom" in caplog.text


def test_the_tray_is_closed_as_the_satellite_stops(brain, make):
    made = tray_pressable(brain, make)
    tray = made.tray
    # As Quit does from the tray's own thread: closed already, and closed again by the clean up.
    tray.close()
    made.stop()
    assert wait_for(lambda: made.exited)
    assert tray.closes == 2


def test_the_tray_is_closed_after_the_link_and_before_the_speaker(brain, make):
    made = tray_pressable(brain, make)
    order = []
    link_stop, speaker_close = made.link.stop, made.speaker.close
    made.link.stop = lambda: (order.append("link"), link_stop())
    made.tray.close = lambda: order.append("tray")
    made.speaker.close = lambda: (order.append("speaker"), speaker_close())
    made.stop()
    assert wait_for(lambda: made.exited)
    assert order == ["link", "tray", "speaker"]


# Conversations - see docs/decisions/0039

class FakeEcho:
    """
    Stands in for the echo canceller: engaged or not, and lined up when the test says. As the
    real one, engaging it starts it from nothing, and it is only ready while it is engaged.
    """

    def __init__(self, engaged=True):
        self._engaged = engaged
        # Each time it was switched, in order - starting as it was made.
        self.switched = []
        # Whether the gap between the speaker and the microphone has been found, which its
        # own thread does some seconds after it starts.
        self.lined_up = False
        # Whether the microphone has been found not to hear the speaker at all, as with headphones.
        self.unheard = False
        self.played = types.SimpleNamespace()

    @property
    def engaged(self):
        return self._engaged

    @engaged.setter
    def engaged(self, on):
        self._engaged = on
        self.switched.append(on)
        self.lined_up = False

    @property
    def ready(self):
        return self._engaged and (self.lined_up or self.unheard)

    def close(self):
        pass


@pytest.fixture
def echoes(make, monkeypatch):
    """Has satellites make a FakeEcho, and gives the list of those made."""
    made = []

    def make_one(config, rate, engaged=True):
        made.append(FakeEcho(engaged))
        return made[-1]

    monkeypatch.setattr(satellite, "make_echo_canceller", make_one)
    return made


def audio_sent(brain, since=0):
    """How many samples of audio the brain has had, from the piece after `since` pieces."""
    return sum(len(piece) for piece in brain.recordings()[since:])


def conversation(brain, on=True):
    brain.say("conversation", on=on)


def start_conversation(brain, made):
    """The brain says a conversation has started, and the satellite has its devices open for it."""
    conversation(brain)
    assert wait_for(lambda: made.microphone.holds == 1 and made.speaker.holds == 1)


def open_listen(brain, made, recording="listen-1"):
    """The brain asks for an open recording, and the satellite is sending it."""
    brain.say("listen", recording=recording, open=True)
    assert wait_for(lambda: len(brain.recordings()) >= 2)


def test_an_open_recording_runs_past_the_cap(brain, make):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    # An ordinary answer ends at the cap.
    brain.say("listen", recording="listen-1")
    assert wait_for(lambda: brain.messages("audio_end"))
    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "limit"}]
    assert audio_sent(brain) == satellite.LIMIT_SECONDS * RATE
    sent = len(brain.recordings())
    assert wait_for(lambda: made._recording is None)

    # An open one goes on past that, and past the most one may ever be told to last.
    brain.say("listen", recording="listen-2", open=True)
    assert wait_for(lambda: audio_sent(brain, sent) >= 45 * RATE, seconds=15)
    assert len(brain.messages("audio_end")) == 1
    assert made._recording is not None and not made._recording.is_set()
    brain.say("stop_listening", recording="listen-2")
    assert wait_for(lambda: made._recording is None)
    # Ended by the brain, which is told nothing of it: it said so.
    assert len(brain.messages("audio_end")) == 1


@pytest.mark.parametrize("pressed", [False, True])
def test_in_a_conversation_a_recording_begun_by_the_wake_word_or_a_press_runs_past_the_cap(brain, make, pressed):
    made = pressable(brain, make) if pressed else make()

    def begin():
        if pressed:
            made._pressed()
        else:
            assert wait_for(lambda: connected(made) and made.wake.listening)
            made.wake.say()

    # Outside a conversation it ends at the cap, as ever.
    begin()
    assert wait_for(lambda: brain.messages("audio_end"))
    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "limit"}]
    assert audio_sent(brain) == satellite.LIMIT_SECONDS * RATE
    sent = len(brain.recordings())
    assert wait_for(lambda: made._recording is None)

    # In one here it is a turn of the conversation, which the brain gives the conversation's longest
    # turn, so it goes on past the cap as an open listen does, until the brain stops it.
    conversation(brain)
    assert wait_for(lambda: made._conversing)
    begin()
    assert wait_for(lambda: audio_sent(brain, sent) >= 2 * satellite.LIMIT_SECONDS * RATE, seconds=15)
    assert len(brain.messages("audio_end")) == 1
    assert made._recording is not None and made._recording.uncapped and not made._recording.is_set()
    # Uncapped, not open: it ends as any wake's or press's does.
    assert not made._recording.open
    brain.say("stop_listening", recording=brain.messages("wake")[-1]["recording"])
    assert wait_for(lambda: made._recording is None)
    assert len(brain.messages("audio_end")) == 1

    # And once it has ended, at the cap again.
    conversation(brain, on=False)
    assert wait_for(lambda: not made._conversing)
    sent = len(brain.recordings())
    begin()
    assert wait_for(lambda: len(brain.messages("audio_end")) == 2)
    assert brain.messages("audio_end")[-1] == {"type": "audio_end", "reason": "limit"}
    assert audio_sent(brain, sent) == satellite.LIMIT_SECONDS * RATE


def test_in_a_conversation_a_press_while_nova_thinks_is_an_ordinary_press(brain, make):
    # With the voice cut-in off - before the echo canceller is ready, say - a press made while Nova is thinking
    # is the user's turn as any press is, only uncapped: a line Nova says without listening ("Let me think about
    # that.") is stopped by it rather than said over them, and a second press ends the turn rather than cutting in.
    made = pressable(brain, make)
    start_conversation(brain, made)
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 1)
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=0.8, kind="reply", paused=False)
    brain.say("stream_audio", np.array([1, 2, 3], np.int16).tobytes(), id="reply-1")
    assert wait_for(lambda: brain.messages("played"))
    assert brain.messages("played")[0]["id"] == "reply-1" and brain.messages("played")[0]["stopped"]
    made._pressed()
    assert wait_for(lambda: brain.messages("audio_end"))
    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "pressed"}]
    assert brain.messages("cut_in") == []


def test_a_conversations_end_crossing_a_wake_leaves_its_recording_for_the_brain_to_end(brain, make):
    # The wake word said just as the conversation ended elsewhere is still a request, which the brain answers - not
    # a recording of the conversation's own, ended with nothing said.
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    conversation(brain)
    assert wait_for(lambda: made._conversing)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 1)
    conversation(brain, on=False)
    assert wait_for(lambda: not made._conversing)
    time.sleep(0.2)
    assert made._recording is not None and not made._recording.is_set()
    brain.say("stop_listening", recording=brain.messages("wake")[-1]["recording"])
    assert wait_for(lambda: made._recording is None)


def test_an_open_listen_stops_nothing_and_plays_nothing(brain, make):
    made = pressable(brain, make)
    brain.say("play_stream", id="music-1", rate=44100, channels=2, volume=0.5, kind="music", paused=False)
    say_a_reply(brain)
    assert wait_for(lambda: len(made.speaker.streams()) == 2 and made.speaker.streams()[1].pieces)
    music, reply = made.speaker.streams()

    brain.say("listen", recording="listen-1", open=True)
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    # Not what a wake word or a press does: neither the reply nor the music is stopped or
    # silenced, the music isn't paused, nothing is played for it, and the brain is told of no
    # stop and no wake. Judged by what was done to them, not by whether the reply happens to
    # be still under way at this moment: a reply may play out by itself, on a busy machine,
    # and that is no stop.
    assert not reply.stopped and not music.stopped and not music.paused
    assert "reply" not in made.speaker.silenced and "music" not in made.speaker.silenced
    assert made.speaker.files() == [] and len(made.speaker.streams()) == 2
    assert [played for played in brain.messages("played") if played.get("stopped") or played.get("id") == "music-1"] == []
    assert brain.messages("wake") == []
    brain.say("stop_listening", recording="listen-1")


def test_a_computer_holds_its_devices_for_a_conversation(brain, make, echoes):
    made = pressable(brain, make)
    (echo,) = echoes
    assert echo.engaged is False and echo.switched == []
    assert made.microphone.holds == 0 and made.speaker.holds == 0

    conversation(brain)
    assert wait_for(lambda: made.microphone.holds == 1 and made.speaker.holds == 1)
    # Engaged once they were open, as it's their being opened afresh which has it start again.
    assert echo.engaged is True and echo.switched == [True]

    # Between recordings they stay open: a press's own recording holds the microphone as it
    # always did, and when it ends, the conversation's hold remains.
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    assert made.microphone.holds == 2
    brain.say("stop_listening")
    assert wait_for(lambda: made._recording is None)
    assert made.microphone.holds == 1 and made.speaker.holds == 1 and echo.engaged is True

    # Said again, it isn't held twice - nor reset, which would drop what the canceller had found.
    conversation(brain)
    time.sleep(0.05)
    assert made.microphone.holds == 1 and echo.switched == [True]

    conversation(brain, on=False)
    assert wait_for(lambda: made.microphone.holds == 0 and made.speaker.holds == 0)
    assert echo.engaged is False and echo.switched == [True, False]
    assert made.microphone.unheld_reads == 0


def test_a_wake_word_satellite_only_notes_a_conversation(brain, make, echoes):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    (echo,) = echoes
    # Always engaged, as it has always been: the speaker and microphone are open throughout.
    assert echo.engaged is True
    conversation(brain)
    assert wait_for(lambda: made._conversing)
    assert made.microphone.holds == 0 and made.speaker.holds == 0 and echo.switched == []
    conversation(brain, on=False)
    assert wait_for(lambda: not made._conversing)
    assert echo.engaged is True and echo.switched == []
    # And it hears the wake word as ever.
    made.wake.say()
    assert wait_for(lambda: brain.messages("wake"))
    brain.say("stop_listening")


def test_losing_the_brain_ends_the_open_devices(brain, make, echoes):
    made = pressable(brain, make)
    (echo,) = echoes
    start_conversation(brain, made)
    assert echo.engaged is True

    brain.drop()
    assert wait_for(lambda: made.microphone.holds == 0 and made.speaker.holds == 0)
    assert echo.engaged is False and made._conversing is False
    # And a conversation which the brain starts on its next connection starts from nothing.
    brain.up = True
    assert wait_for(lambda: len(brain.hellos) == 2 and connected(made))
    conversation(brain)
    assert wait_for(lambda: made.microphone.holds == 1 and made.speaker.holds == 1)
    assert echo.switched == [True, False, True]


def test_starting_a_conversation_unmutes_windows(brain, make, pc, caplog):
    caplog.set_level("INFO")
    made = pressable(brain, make)
    volume = made.system_volume
    volume.muted = volume.mic_muted = True
    conversation(brain)
    assert wait_for(lambda: volume.mic_muted is False and volume.muted is False)
    assert volume.mic_unmutes == 1 and volume.unmutes == 1
    assert "The computer's microphone was muted, so it's unmuted for this turn" in caplog.text

    # A turn's end doesn't mute it again, as it would after a press: it stays on for the
    # whole conversation...
    end_turn(brain)
    time.sleep(0.2)
    assert volume.mic_muted is False and volume.mic_changes == []
    # ...and is as a press leaves it once the conversation is over.
    conversation(brain, on=False)
    assert wait_for(lambda: volume.mic_muted is True)
    assert volume.mic_changes == [True]


def test_a_conversation_which_ends_with_the_brain_lost_mutes_the_microphone_again(brain, make, pc):
    made = pressable(brain, make)
    made.system_volume.mic_muted = True
    conversation(brain)
    assert wait_for(lambda: made.system_volume.mic_muted is False)
    brain.drop()
    assert wait_for(lambda: made.system_volume.mic_muted is True)
    assert made.system_volume.mic_changes == [True]


def test_a_conversation_which_isnt_on_or_off_is_ignored(brain, make, caplog):
    made = pressable(brain, make)
    with caplog.at_level("WARNING"):
        brain.say("conversation", on="yes")
        brain.say("conversation")
        brain.say("conversation", on=1)
        # Ahead of the next message, which the link handles after these.
        brain.say("state", volumes={"general": 0.25}, muted=False)
        assert wait_for(lambda: made.state.volume("general") == 0.25)
    assert made.microphone.holds == 0 and made.speaker.holds == 0 and made._conversing is False
    assert caplog.text.count("isn't on or off") == 3


def test_a_brain_which_knows_nothing_of_conversations_leaves_the_satellite_as_it_was(brain, make, echoes):
    made = pressable(brain, make)
    (echo,) = echoes
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    # Only the recording's own hold, and nothing engaged or asked of the canceller.
    assert made.microphone.holds == 1 and made.speaker.holds == 0
    assert echo.engaged is False and echo.switched == []
    brain.say("stop_listening")
    assert wait_for(lambda: made.microphone.holds == 0)
    # An ordinary listen is capped at its limit, as ever.
    brain.say("listen", recording="listen-1")
    assert wait_for(lambda: brain.messages("audio_end"))
    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "limit"}]
    assert brain.messages("cut_in") == []


def test_the_satellite_says_it_knows_conversations(brain, make):
    pressable(brain, make)
    assert brain.hellos[0]["conversations"] is True
    make("kitchen")
    assert wait_for(lambda: len(brain.hellos) == 2)
    assert brain.hellos[1]["conversations"] is True


def test_a_press_over_a_reply_in_an_open_recording_cuts_in(brain, make):
    made = pressable(brain, make)
    start_conversation(brain, made)
    open_listen(brain, made)
    brain.say("play_stream", id="music-1", rate=44100, channels=2, volume=0.5, kind="music", paused=False)
    say_a_reply(brain)
    assert wait_for(lambda: len(made.speaker.streams()) == 2 and made.speaker.streams()[1].pieces)
    music, reply = made.speaker.streams()
    made._pressed()

    assert wait_for(lambda: brain.messages("cut_in"))
    assert brain.messages("cut_in") == [{"type": "cut_in", "recording": "listen-1"}]
    # The reply stopped here at once, and nothing else with it.
    assert reply.stopped and not music.paused and not music.done
    # Told to the brain before the end of the reply it stopped, as for the wake word.
    assert wait_for(lambda: brain.messages("played"))
    assert brain.kinds().index("cut_in") < brain.kinds().index("played")
    # The press's own sound, which is heard, though the reply was stopped.
    assert made.speaker.files() == [os.path.join(made.sounds_folder, "listening.wav")]
    assert not made.speaker.playing[-1].stopped

    # And the recording goes on: it isn't ended, nor is another made of the press.
    sent = len(brain.recordings())
    assert wait_for(lambda: len(brain.recordings()) > sent + 1)
    assert brain.messages("audio_end") == [] and brain.messages("wake") == []
    assert made._recording is not None and not made._recording.is_set()
    # A second press with nothing playing now ends it.
    made._pressed()
    assert wait_for(lambda: brain.messages("audio_end"))
    brain.say("stop_listening", recording="listen-1")


def test_a_press_cutting_in_unmutes_windows_before_its_sound_as_any_press_does(brain, make, pc):
    made = pressable(brain, make)
    start_conversation(brain, made)
    open_listen(brain, made)
    # Muted by hand since the conversation began.
    volume = made.system_volume
    volume.muted = True
    volume.log = order = []
    made.speaker.play_file = lambda *args, **kwargs: order.append("chime")
    say_a_reply(brain)
    assert wait_for(lambda: made.speaker.streams() and made.speaker.streams()[0].pieces)
    made._pressed()
    assert wait_for(lambda: brain.messages("cut_in"))
    assert wait_for(lambda: order == ["unmute", "chime"])
    assert volume.muted is False


def test_a_press_with_nothing_playing_ends_the_turn(brain, make):
    made = pressable(brain, make)
    start_conversation(brain, made)
    open_listen(brain, made)
    made._pressed()

    assert wait_for(lambda: brain.messages("audio_end"))
    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "pressed"}]
    assert brain.messages("cut_in") == [] and brain.messages("wake") == []
    # A reply which has finished playing isn't one to cut in on either.
    assert wait_for(lambda: made._recording is None)


def test_a_press_over_a_reply_which_has_finished_ends_the_open_recording(brain, make):
    made = pressable(brain, make)
    start_conversation(brain, made)
    open_listen(brain, made)
    say_a_reply(brain)
    assert wait_for(lambda: made.speaker.streams() and made.speaker.streams()[0].pieces)
    made.speaker.streams()[0].finish()
    made._pressed()
    assert wait_for(lambda: brain.messages("audio_end"))
    assert brain.messages("cut_in") == []


def test_a_press_over_a_reply_in_an_ordinary_recording_ends_it_as_before(brain, make):
    made = pressable(brain, make)
    brain.say("listen", recording="listen-1")
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    say_a_reply(brain)
    assert wait_for(lambda: made.speaker.streams() and made.speaker.streams()[0].pieces)
    (reply,) = made.speaker.streams()
    made._pressed()
    assert wait_for(lambda: brain.messages("audio_end"))
    assert brain.messages("audio_end") == [{"type": "audio_end", "reason": "pressed"}]
    assert brain.messages("cut_in") == [] and not reply.stopped


def test_a_press_recording_which_the_brain_makes_open_isnt_cut_short_by_replies(brain, make):
    # Pressed to start a turn in a conversation, which the brain then asks to be open: its reply
    # plays over it, as one does over any open recording, rather than being stopped as it starts.
    made = pressable(brain, make)
    made._pressed()
    assert wait_for(lambda: len(brain.recordings()) >= 1)
    brain.say("listen", recording="listen-1", open=True)
    assert wait_for(lambda: made._recording is not None and made._recording.open)
    say_a_reply(brain)
    assert wait_for(lambda: made.speaker.streams() and made.speaker.streams()[0].pieces)
    (reply,) = made.speaker.streams()
    assert not reply.stopped

    # A press cuts in on it, and the brain knows the recording by the number it gave.
    made._pressed()
    assert wait_for(lambda: brain.messages("cut_in"))
    assert brain.messages("cut_in") == [{"type": "cut_in", "recording": "listen-1"}]
    assert reply.stopped


def test_a_listen_which_is_open_lifts_the_cap_of_the_recording_it_is_the_answer_to(brain, make):
    made = make()
    assert wait_for(lambda: connected(made) and made.wake.listening)
    made.wake.say()
    assert wait_for(lambda: len(brain.recordings()) >= 2)
    brain.say("listen", recording="listen-1", open=True)
    assert wait_for(lambda: audio_sent(brain) >= 15 * RATE, seconds=10)
    assert brain.messages("audio_end") == []
    brain.say("stop_listening", recording="listen-1")
    assert wait_for(lambda: made._recording is None)


def test_the_satellite_says_when_its_echo_canceller_is_ready(brain, make, echoes):
    made = pressable(brain, make)
    (echo,) = echoes
    # Once, as it connects, and not ready: nothing is engaged between conversations.
    assert wait_for(lambda: brain.messages("echo_ready"))
    assert brain.messages("echo_ready") == [{"type": "echo_ready", "ready": False}]

    start_conversation(brain, made)
    # Not ready yet: it has a gap to find, which takes some seconds of sound.
    time.sleep(0.1)
    assert brain.messages("echo_ready") == [{"type": "echo_ready", "ready": False}]
    echo.lined_up = True
    assert wait_for(lambda: len(brain.messages("echo_ready")) == 2)
    assert brain.messages("echo_ready")[1] == {"type": "echo_ready", "ready": True}
    # Said when it changes, not on every look.
    time.sleep(0.15)
    assert len(brain.messages("echo_ready")) == 2

    # The conversation ends: not ready, said at once.
    conversation(brain, on=False)
    assert wait_for(lambda: len(brain.messages("echo_ready")) == 3)
    assert brain.messages("echo_ready")[2] == {"type": "echo_ready", "ready": False}


def test_the_satellite_says_when_its_microphone_doesnt_hear_its_speaker(brain, make, echoes):
    made = pressable(brain, make)
    (echo,) = echoes
    start_conversation(brain, made)
    # Headphones: ready, with nothing to take out.
    echo.unheard = True
    assert wait_for(lambda: len(brain.messages("echo_ready")) == 2)
    assert brain.messages("echo_ready")[1] == {"type": "echo_ready", "ready": True, "unheard": True}
    # The speaker heard after all, and lined up: still ready, but said, as the voice no longer cuts in.
    echo.lined_up = True
    echo.unheard = False
    assert wait_for(lambda: len(brain.messages("echo_ready")) == 3)
    assert brain.messages("echo_ready")[2] == {"type": "echo_ready", "ready": True}
    # Between conversations it isn't ready, whatever it found in the last.
    echo.unheard = True
    conversation(brain, on=False)
    assert wait_for(lambda: brain.messages("echo_ready")[-1] == {"type": "echo_ready", "ready": False})


def test_a_wake_word_satellites_canceller_is_ready_once_it_has_found_the_gap(brain, make, echoes):
    make()
    (echo,) = echoes
    assert wait_for(lambda: brain.messages("echo_ready"))
    assert brain.messages("echo_ready") == [{"type": "echo_ready", "ready": False}]
    echo.lined_up = True
    assert wait_for(lambda: len(brain.messages("echo_ready")) == 2)
    assert brain.messages("echo_ready")[1]["ready"] is True


def test_a_satellite_with_no_canceller_says_so_each_time_it_connects(brain, make):
    made = pressable(brain, make)
    assert wait_for(lambda: brain.messages("echo_ready"))
    conversation(brain)
    assert wait_for(lambda: made.microphone.holds == 1)
    time.sleep(0.1)
    assert brain.messages("echo_ready") == [{"type": "echo_ready", "ready": False}]

    # A brain which has just started hears it again.
    brain.sockets[-1].shutdown(socket.SHUT_RDWR)
    assert wait_for(lambda: len(brain.messages("echo_ready")) == 2)
    assert brain.messages("echo_ready")[1] == {"type": "echo_ready", "ready": False}


def test_the_end_of_a_conversation_ends_an_open_recording_and_leaves_the_orb_hidden(brain, make, pc, orbs):
    made = pressable(brain, make)
    orb = made.orb
    start_conversation(brain, made)
    open_listen(brain, made)
    assert wait_for(lambda: orb.shown == ["listening"])

    conversation(brain, on=False)
    assert wait_for(lambda: made._recording is None)
    # Hidden, not thinking: there is nothing for Nova to answer.
    assert wait_for(lambda: orb.shown == ["listening", "hidden"])
    time.sleep(0.1)
    assert orb.shown == ["listening", "hidden"]
    assert made.microphone.holds == 0


def test_an_open_recording_shows_listening_through_a_reply_and_a_press_ends_it(brain, make, pc, orbs):
    made = pressable(brain, make)
    orb = made.orb
    start_conversation(brain, made)
    open_listen(brain, made)
    say_a_reply(brain)
    assert wait_for(lambda: made.speaker.streams() and made.speaker.streams()[0].pieces)
    # Listening outranks speaking, as it does for any recording.
    assert orb.shown == ["listening"]
    made._pressed()
    assert wait_for(lambda: brain.messages("cut_in"))
    assert orb.shown == ["listening"]
    made._pressed()
    assert wait_for(lambda: orb.shown[-1] == "thinking")
    brain.say("stop_listening", recording="listen-1")


def test_losing_the_brain_during_an_open_recording_leaves_the_orb_hidden(brain, make, pc, orbs):
    made = pressable(brain, make)
    orb = made.orb
    start_conversation(brain, made)
    open_listen(brain, made)
    assert wait_for(lambda: orb.shown == ["listening"])
    brain.drop()
    assert wait_for(lambda: orb.shown[-1] == "hidden")
    assert wait_for(lambda: made._recording is None and made.microphone.holds == 0)
    # The microphone closing is never silent: the brain can't be reached is said, once - not
    # by which of the recording's own check and the link being lost came first.
    assert wait_for(lambda: PHRASE in made.speaker.files())
    time.sleep(0.3)
    assert made.speaker.files().count(PHRASE) == 1


def test_an_open_listen_after_the_stop_of_the_last_starts_from_where_it_was_asked(brain, make):
    # The brain stops one open recording and asks for the next at once, before the main
    # loop has seen the stop and finished sending the first.
    made = pressable(brain, make)
    start_conversation(brain, made)
    open_listen(brain, made, "listen-1")
    first = made._recording
    sent = len(brain.recordings())
    # Both handled in a moment, on this thread, as the link's would be one after the other.
    made._stop_listening({"recording": "listen-1"}, b"")
    asked_at = made.microphone.position
    made._listen({"recording": "listen-2", "open": True}, b"")
    assert first.is_set()
    # A recording of its own, under its own number.
    assert wait_for(lambda: made._recording is not None and made._recording is not first)
    second = made._recording
    assert second.ids == {"listen-2"} and second.open and second.latest == "listen-2"
    assert wait_for(lambda: len(brain.recordings()) >= sent + 3)
    # From where it was asked for, and so nothing of the first's is sent again.
    pieces = brain.recordings()[sent:]
    # (Each sample is its own position, modulo 32768.) Not before it was asked for, and soon after.
    assert 0 <= (int(pieces[0][0]) - asked_at) % 32768 < RATE
    # And carrying on from there, with no piece of the first's repeated.
    assert all(int(after[0]) == (int(before[0]) + len(before)) % 32768 for before, after in zip(pieces, pieces[1:]))

    # Stopping the first again, late, doesn't end the second.
    brain.say("stop_listening", recording="listen-1")
    time.sleep(0.1)
    assert not second.is_set() and brain.messages("audio_end") == []
    brain.say("stop_listening", recording="listen-2")
    assert wait_for(lambda: second.is_set())
    assert wait_for(lambda: made._recording is None)


def test_an_open_listen_while_one_is_going_carries_it_on_and_sends_nothing_twice(brain, make):
    made = pressable(brain, make)
    start_conversation(brain, made)
    open_listen(brain, made, "listen-1")
    first = made._recording
    brain.say("listen", recording="listen-2", open=True)
    assert wait_for(lambda: first.ids == {"listen-1", "listen-2"})
    # The same recording, which the brain stops by either number, and no other is waiting for its turn.
    assert made._listen_from is None
    brain.say("stop_listening", recording="listen-2")
    assert wait_for(lambda: made._recording is None)
    sent = len(brain.recordings())
    time.sleep(0.3)
    assert len(brain.recordings()) == sent and made._recording is None


# The Mac's own parts - see docs/decisions/0041

MAC_APPS = [{"id": "cccccccccccc", "name": "Safari", "kind": "app", "target": "com.apple.Safari"},
            {"id": "dddddddddddd", "name": "Visual Studio Code", "kind": "app", "target": "com.microsoft.VSCode"}]


class FakeMacWindows(FakePcWindows):
    """Stands in for mac_windows, as FakePcWindows does for pc_windows - and can refuse "close this" as macOS does without Accessibility."""

    def __init__(self, loads=True):
        super().__init__(loads)
        self.open = ["Safari", "Visual Studio Code"]
        self.front = "Safari"
        self.allowed = True

    def close_front(self):
        if not self.allowed:
            raise PermissionError("Nova isn't allowed to use the Accessibility API")
        return super().close_front()


class FakeMacApps:
    """Stands in for mac_apps, counting how often its catalogue is built."""

    def __init__(self):
        self.built = 0

    def catalogue(self):
        self.built += 1
        return [dict(app) for app in MAC_APPS]


class FakeMacMedia(FakeWindowsMedia):
    made = []

    def __init__(self, on_button):
        super().__init__(on_button)
        FakeMacMedia.made.append(self)


class FakeTouchID(FakeWindowsHello):
    made = []

    def __init__(self):
        super().__init__()
        FakeTouchID.made.append(self)


class NoTouchID(FakeTouchID):
    available = False


@pytest.fixture
def mac(monkeypatch, downloads):
    """
    Has satellites take this for a Mac, with fakes of its windows, apps, volume, media and
    Touch ID - and of the PC's, so a test sees nothing of Windows' is used there.
    """
    fake = types.SimpleNamespace(windows=FakeMacWindows(), apps=FakeMacApps(), pc_windows=FakePcWindows(),
                                 pc_apps=FakeMacApps())
    FakeMacMedia.made, FakeTouchID.made, FakeWindowsMedia.made, FakeWindowsHello.made = [], [], [], []
    monkeypatch.setattr(satellite, "_on_windows", lambda: False)
    monkeypatch.setattr(satellite, "_on_mac", lambda: True)
    monkeypatch.setattr(satellite, "mac_windows", fake.windows)
    monkeypatch.setattr(satellite, "mac_apps", fake.apps)
    monkeypatch.setattr(satellite, "pc_windows", fake.pc_windows)
    monkeypatch.setattr(satellite, "pc_apps", fake.pc_apps)
    monkeypatch.setattr(satellite, "SystemVolume", FakeSystemVolume)
    monkeypatch.setattr(satellite, "MacMedia", FakeMacMedia)
    monkeypatch.setattr(satellite, "WindowsMedia", FakeWindowsMedia)
    monkeypatch.setattr(satellite, "TouchID", FakeTouchID)
    monkeypatch.setattr(satellite, "WindowsHello", FakeWindowsHello)
    # macOS lets it have the microphone, and was asked long ago: see the permission fixture.
    monkeypatch.setattr(satellite, "mac_permission", lambda: "allowed")
    monkeypatch.setattr(satellite, "ask_mac_permission", lambda answered: False)
    # And lets all three of its LaunchAgents run in the background: see the background fixture.
    monkeypatch.setattr(satellite, "agent_standing", lambda label: "on")
    return fake


def test_hello_flags_on_a_mac(brain, make, mac):
    made = pressable(brain, make)
    hello = brain.hellos[-1]
    assert hello["opens"] is True and hello["system_volume"] is True
    assert hello["media_controls"] is True and hello["approves"] is True
    assert made.media is FakeMacMedia.made[0] and made.hello is FakeTouchID.made[0]
    assert wait_for(lambda: sent_lists(brain, "apps"))
    assert sent_lists(brain, "apps")[0] == [{"id": "cccccccccccc", "name": "Safari", "kind": "app"},
                                            {"id": "dddddddddddd", "name": "Visual Studio Code", "kind": "app"}]
    assert wait_for(lambda: sent_lists(brain, "windows"))
    assert sent_lists(brain, "windows")[0] == ["Safari", "Visual Studio Code"]
    # Nothing of Windows' is made or asked.
    assert FakeWindowsMedia.made == FakeMacMedia.made and FakeWindowsHello.made == FakeTouchID.made
    assert mac.pc_apps.built == 0 and mac.pc_windows.installed is None


def test_the_mac_opens_and_closes_through_its_own_module(brain, make, mac):
    made = pressable(brain, make)
    assert wait_for(lambda: made._apps)
    assert ask_computer(brain, "computer-1", action="open", item="cccccccccccc") == {
        "type": "computer_done", "id": "computer-1", "said": "Opening Safari."}
    assert mac.windows.started == ["com.apple.Safari"]
    assert wait_for(lambda: mac.windows.fronted == [(frozenset({1}), False)])
    assert ask_computer(brain, "computer-2", action="close", name="safari")["said"] == "Closing Safari."
    assert mac.windows.closed == ["Safari"]
    assert ask_computer(brain, "computer-3", action="hide_front")["said"] == "Hiding Safari."
    assert mac.windows.fronts_hidden == 1
    assert mac.pc_windows.started == [] and mac.pc_windows.closed == [] and mac.pc_windows.fronts_hidden == 0
    # The catalogue is built as the satellite starts, not for each request.
    assert mac.apps.built == 1


def test_close_this_without_accessibility_says_so(brain, make, mac):
    pressable(brain, make)
    mac.windows.allowed = False
    assert ask_computer(brain, "computer-1", action="close_front")["error"] == satellite.NEEDS_ACCESS
    # In the shape of every sentence about something macOS must allow, with the whole path.
    assert satellite.NEEDS_ACCESS == ("I'm not allowed to close windows yet. Allow Nova in System Settings, "
                                      "Privacy and Security, Accessibility.")


class FakePermission:
    """Stands in for macOS's word on the microphone: how it stands now, and its prompt when asked."""

    def __init__(self, status):
        self.status = status
        self.asked = []

    def look(self):
        return self.status

    def ask(self, answered):
        self.asked.append(answered)
        return True


@pytest.fixture
def permission(monkeypatch, mac):
    """Has a Mac's satellites ask this how macOS stands on the microphone: allowed, until a test says otherwise."""
    fake = FakePermission("allowed")
    monkeypatch.setattr(satellite, "mac_permission", fake.look)
    monkeypatch.setattr(satellite, "ask_mac_permission", fake.ask)
    # The looks between presses are for the tests which set this to make.
    monkeypatch.setattr(satellite, "ALLOWED_EVERY", 1000)
    return fake


def test_a_mac_refused_the_microphone_shows_it_and_tells_the_brain_before_any_press(brain, make, permission, caplog):
    # macOS hands a refused app silence, so it looked connected and ready, and was deaf.
    permission.status = "refused"
    with caplog.at_level(logging.WARNING):
        made = tray_pressable(brain, make)
    assert wait_for(lambda: brain.messages("microphone") == [{"type": "microphone", "problem": "mic_refused"}])
    assert made._app_state().reason == "mic_refused" and made._app_state().connected is True
    assert caplog.text.count(satellite.MIC_REFUSED) == 1
    # Nothing is asked of him, said or recorded until he presses.
    assert permission.asked == [] and brain.messages("say") == [] and brain.messages("wake") == []


def unheard_wake(number, talked_over=False):
    """The wake a press sends when macOS isn't letting Nova use the microphone, by the recording's number."""
    return {"type": "wake", "talked_over": talked_over, "pre_roll": 0, "recording": f"wake-{number}",
            "pressed": True, "unheard": "mic_refused"}


CANCELLED = {"type": "audio_end", "reason": "cancelled"}


def test_a_press_on_a_mac_refused_the_microphone_tells_the_brain_why_it_cant_be_heard_and_records_nothing(
        brain, make, permission):
    # It played the press sound, showed the orb listening, sent the brain silence, and then nothing.
    permission.status = "refused"
    made = pressable(brain, make)
    made._pressed()
    assert wait_for(lambda: brain.messages("audio_end") == [CANCELLED])
    assert wait_for(lambda: not made._press_pending and made._recording is None)
    # The press itself is told as any press is, with why nothing follows it: Nova says that as
    # her reply. Its recording is over before it began, with no audio and no microphone opened.
    assert brain.messages("wake") == [unheard_wake(1)]
    assert brain.kinds().index("wake") < brain.kinds().index("audio_end")
    assert brain.recordings() == [] and made.microphone.holds == 0
    # No sound for a press which can't be listened to, and the brain is waited on for its words.
    assert made.speaker.files() == []
    assert made._busy() == "thinking"
    brain.say("allow", kind="announcement")
    assert wait_for(lambda: made._busy() is None)
    # Each press is told again - and a look which fails isn't taken for macOS having allowed it.
    permission.status = None
    made._pressed()
    assert wait_for(lambda: brain.messages("wake") == [unheard_wake(1), unheard_wake(2)])
    assert wait_for(lambda: brain.messages("audio_end") == [CANCELLED] * 2)
    assert made._app_state().reason == "mic_refused" and brain.recordings() == []
    brain.say("allow", kind="announcement")

    # Allowed since, in System Settings: the next press finds out there and then, and is heard.
    permission.status = "allowed"
    made._pressed()
    assert wait_for(lambda: brain.recordings())
    assert "unheard" not in brain.messages("wake")[2] and brain.messages("audio_end") == [CANCELLED] * 2
    assert made.speaker.files() == [os.path.join(made.sounds_folder, "listening.wav")]
    assert wait_for(lambda: brain.messages("microphone")[-1] == {"type": "microphone", "problem": None})
    assert made._app_state().reason != "mic_refused"
    brain.say("stop_listening")


def test_a_refused_press_still_stops_a_reply_pauses_the_music_and_silences_what_rings(brain, make, permission):
    # A press is how he cuts Nova short and how he quietens a ring: a microphone macOS has
    # refused must not take that away, though nothing can be recorded.
    permission.status = "refused"
    made = pressable(brain, make)
    brain.say("play_stream", id="music-1", rate=44100, channels=2, volume=0.5, kind="music", paused=False)
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=0.8, kind="reply", paused=False)
    brain.say("stream_audio", np.array([1, 2, 3], np.int16).tobytes(), id="reply-1")
    brain.say("play_stream", id="ring-1", rate=22050, channels=1, volume=1.0, kind="announcement", paused=False)
    assert wait_for(lambda: len(made.speaker.streams()) == 3 and made.speaker.streams()[1].pieces)
    music, reply, ring = made.speaker.streams()
    made._pressed()

    assert wait_for(lambda: brain.messages("audio_end") == [CANCELLED])
    # The reply is cut short, and the brain told the press came over it, before its end.
    assert reply.stopped
    assert brain.messages("wake") == [unheard_wake(1, talked_over=True)]
    assert wait_for(lambda: any(played["id"] == "reply-1" for played in brain.messages("played")))
    assert brain.kinds().index("wake") < brain.kinds().index("played")
    # The music is paused, not stopped, for the brain to carry on once Nova has said why.
    assert music.paused and not music.done
    # And what was going off is quiet, with anything more of its kind, until the brain lets it back.
    assert ring.stopped and "announcement" in made.speaker.silenced
    assert made.speaker.files() == [] and made.microphone.holds == 0 and brain.recordings() == []
    brain.say("allow", kind="announcement")
    assert wait_for(lambda: "announcement" not in made.speaker.silenced)


def test_a_refused_press_never_shows_the_orb_listening(brain, make, permission, orbs):
    permission.status = "refused"
    made = pressable(brain, make)
    made._pressed()
    assert wait_for(lambda: brain.messages("audio_end") == [CANCELLED])
    # Only Nova's words, when they come, and then nothing.
    say_a_reply(brain)
    assert wait_for(lambda: made.orb.shown == ["speaking"])
    brain.say("stream_end", id="reply-1")
    brain.say("allow", kind="announcement")
    assert wait_for(lambda: made.orb.shown == ["speaking", "hidden"])


def test_a_refused_press_unmutes_the_mac_so_nova_is_heard(brain, make, permission):
    permission.status = "refused"
    made = pressable(brain, make)
    made.system_volume.muted = True
    made._pressed()
    assert wait_for(lambda: brain.messages("audio_end") == [CANCELLED])
    assert made.system_volume.unmutes == 1 and made.system_volume.muted is False
    # The microphone's own mute is left alone, as nothing is recorded.
    assert made.system_volume.mic_unmutes == 0 and made._mic_held_open is False
    brain.say("allow", kind="announcement")

    # A Mac which can't be asked whether it is muted still has it said.
    made.system_volume.fail = True
    made._pressed()
    assert wait_for(lambda: brain.messages("audio_end") == [CANCELLED] * 2)
    assert len(brain.messages("wake")) == 2


def test_a_refused_press_with_no_brain_gets_the_phrase_as_any_press_does(brain, make, permission):
    # Nova can only say it through the brain: without one, that is what the press is told.
    brain.up = False
    permission.status = "refused"
    made = make(satellite={"trigger": "push_to_talk"})
    made._pressed()
    assert wait_for(lambda: PHRASE in made.speaker.files())
    assert made.speaker.files() == [PHRASE]
    assert wait_for(lambda: made._recording is None and not made._press_pending)


def test_a_mac_which_never_asked_for_the_microphone_asks_as_nova_starts(brain, make, permission, caplog):
    # macOS only asked at the first press, whose recording was silence until he answered.
    permission.status = "unasked"
    with caplog.at_level(logging.INFO):
        made = tray_pressable(brain, make)
        assert wait_for(lambda: len(permission.asked) == 1)
        assert "macOS has never asked whether Nova may use the microphone, so it asks now" in caplog.text
        # Nothing is wrong yet, and nothing was pressed.
        assert made._app_state().reason != "mic_refused" and brain.messages("microphone") == []
        # "away" goes after the brain is told of the microphone as it connects: a refusal in the middle of that
        # is told by both, which does no harm, but here only one is looked for.
        assert wait_for(lambda: "away" in brain.kinds())
        # He says no to macOS's prompt, which answers on a thread of its own.
        permission.status = "refused"
        threading.Thread(target=permission.asked[0], args=(False,), daemon=True).start()
        assert wait_for(lambda: brain.messages("microphone") == [{"type": "microphone", "problem": "mic_refused"}])
    assert made._app_state().reason == "mic_refused"
    assert "Nova was refused the microphone when macOS asked" in caplog.text and satellite.MIC_REFUSED in caplog.text
    # The icon is told, to draw it again.
    assert made.tray.changes


@pytest.mark.parametrize("status", ["unasked", None])
def test_a_press_while_macos_has_yet_to_answer_or_cant_be_asked_goes_ahead_as_it_always_has(brain, make, permission,
                                                                                           status, caplog):
    # Opening the microphone is what raised macOS's prompt until now, and a Mac which can't be
    # asked is never taken for one which refused.
    permission.status = status
    with caplog.at_level(logging.WARNING):
        made = pressable(brain, make)
        made._pressed()
        assert wait_for(lambda: brain.recordings())
        brain.say("stop_listening")
        assert wait_for(lambda: made._recording is None)
    # One which can't be asked is said once, as Nova starts, however often it is pressed.
    assert caplog.text.count("macOS couldn't be asked whether Nova may use the microphone") == (status is None)
    assert brain.messages("say") == [] and brain.messages("microphone") == []
    assert made.speaker.files() == [os.path.join(made.sounds_folder, "listening.wav")]


def test_a_mac_allowed_the_microphone_again_mends_its_icon_without_a_press(brain, make, permission, monkeypatch,
                                                                           caplog):
    monkeypatch.setattr(satellite, "ALLOWED_EVERY", 0.02)
    permission.status = "refused"
    made = tray_pressable(brain, make)
    assert wait_for(lambda: brain.messages("microphone") == [{"type": "microphone", "problem": "mic_refused"}])
    before = len(made.tray.changes)
    with caplog.at_level(logging.INFO):
        permission.status = "allowed"
        assert wait_for(lambda: len(brain.messages("microphone")) == 2)
    assert brain.messages("microphone")[1] == {"type": "microphone", "problem": None}
    assert made._app_state().reason != "mic_refused" and len(made.tray.changes) > before
    assert "macOS is letting Nova use the microphone again" in caplog.text
    # Told once for each change, however many looks find the same.
    time.sleep(0.1)
    assert len(brain.messages("microphone")) == 2


def test_a_refused_microphone_is_told_to_each_brain_reached(brain, make, permission):
    # A brain started again knows nothing of it, and one with nothing wrong is told nothing.
    permission.status = "refused"
    made = pressable(brain, make)
    assert wait_for(lambda: len(brain.messages("microphone")) == 1)
    brain.up = False
    brain.sockets[-1].shutdown(socket.SHUT_RDWR)
    assert wait_for(lambda: not connected(made))
    brain.up = True
    assert wait_for(lambda: len(brain.messages("microphone")) == 2)
    assert brain.messages("microphone")[1] == {"type": "microphone", "problem": "mic_refused"}


def test_the_menus_line_for_a_refused_microphone_opens_where_it_is_allowed(brain, make, permission, monkeypatch,
                                                                           caplog):
    opened = []
    monkeypatch.setattr(satellite.mac_power, "open_pane", opened.append)
    made = tray_pressable(brain, make)
    made._menu_chosen("microphone_pane")
    assert opened == ["microphone"]

    # One which can't be opened is logged, and never raised into the tray's thread.
    def fails(pane):
        raise subprocess.TimeoutExpired(["open"], 10)

    monkeypatch.setattr(satellite.mac_power, "open_pane", fails)
    with caplog.at_level(logging.WARNING):
        made._menu_chosen("microphone_pane")
    assert "Couldn't open System Settings (TimeoutExpired)" in caplog.text


def test_nothing_is_asked_about_the_microphone_off_a_mac(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "mac_permission", lambda: pytest.fail("asked off a Mac"))
    monkeypatch.setattr(satellite, "ask_mac_permission", lambda answered: pytest.fail("asked off a Mac"))
    made = pressable(brain, make)
    assert made._look_at_mic_permission() is None
    made._pressed()
    assert wait_for(lambda: brain.recordings())
    assert brain.messages("microphone") == [] and brain.messages("say") == []
    brain.say("stop_listening")


LOGON, START, UPDATE = satellite.LOGON_AGENT, satellite.START_AGENT, satellite.UPDATE_AGENT


@pytest.fixture
def background(monkeypatch, mac, tmp_path):
    """
    Has a Mac's satellites ask this how macOS stands on each of Nova's LaunchAgents - all "on"
    until a test says otherwise - with the mark for "Start at login" in a folder of the test's.
    """
    standing = {LOGON: "on", START: "on", UPDATE: "on"}
    monkeypatch.setattr(satellite, "agent_standing", lambda label: standing[label])
    monkeypatch.setattr(satellite, "NO_LOGON_MARK", str(tmp_path / "no_logon_start"))
    monkeypatch.setattr(satellite, "ALLOWED_EVERY", 1000)
    return standing


def test_a_mac_which_wont_start_nova_at_login_doesnt_tick_it_and_says_where_to_allow_it(brain, make, background,
                                                                                        monkeypatch, caplog):
    # "Start at login" stayed ticked, and nothing started.
    background[LOGON] = "off"
    opened = []
    monkeypatch.setattr(satellite.mac_power, "open_pane", opened.append)
    with caplog.at_level(logging.WARNING):
        made = tray_pressable(brain, make)
        # A moment after the icon appears, not with it: see the test of what making it asks.
        assert wait_for(lambda: "macOS isn't letting Nova run in the background" in caplog.text)
    state = made._app_state()
    assert state.at_logon is False and state.reason == "background_off"
    assert caplog.text.count("macOS isn't letting Nova run in the background") == 1
    assert "what starts it at login" in caplog.text
    # The menu's line saying so opens Login Items.
    made._menu_chosen("login_items_pane")
    assert opened == ["login_items"]
    # And so does choosing Start at login: Nova's own choice is already yes, and stays so.
    with caplog.at_level(logging.INFO):
        made._menu_chosen("at_logon")
    assert opened == ["login_items"] * 2 and not os.path.exists(satellite.NO_LOGON_MARK)
    assert "Nova is to start at sign-in, but macOS has that switched off, so Login Items is opened" in caplog.text


def test_the_update_agent_switched_off_is_said_though_nova_still_starts_at_login(brain, make, background, caplog):
    background[UPDATE] = "off"
    with caplog.at_level(logging.WARNING):
        made = tray_pressable(brain, make)
        assert wait_for(lambda: "what installs its updates" in caplog.text)
    state = made._app_state()
    assert state.at_logon is True and state.reason == "background_off"
    # His own choice still works as it always has.
    made._menu_chosen("at_logon")
    assert os.path.exists(satellite.NO_LOGON_MARK) and made._app_state().at_logon is False


def test_a_login_agent_macos_cant_find_isnt_ticked_either(brain, make, background, caplog):
    background[LOGON] = "missing"
    with caplog.at_level(logging.WARNING):
        made = tray_pressable(brain, make)
        # Nothing to switch on in Login Items: Nova needs installing again, which the log says.
        assert wait_for(lambda: f"macOS can't find Nova's LaunchAgent {LOGON} (what starts it at login)"
                        in caplog.text)
    assert made._app_state().at_logon is False and made._app_state().reason != "background_off"


def test_switching_nova_back_on_in_login_items_mends_the_menu_within_a_look(brain, make, background, monkeypatch,
                                                                           caplog):
    monkeypatch.setattr(satellite, "ALLOWED_EVERY", 0.02)
    background[LOGON] = background[UPDATE] = "off"
    made = tray_pressable(brain, make)
    assert wait_for(lambda: made._app_state().reason == "background_off")
    before = len(made.tray.changes)
    with caplog.at_level(logging.INFO):
        background[LOGON] = background[UPDATE] = "on"
        assert wait_for(lambda: made._app_state().reason != "background_off")
    assert made._app_state().at_logon is True and len(made.tray.changes) > before
    assert "macOS is letting all of Nova run in the background again" in caplog.text


def test_a_mac_which_cant_be_asked_about_the_background_is_as_it_always_was(brain, make, background, monkeypatch,
                                                                            caplog):
    asked = []
    monkeypatch.setattr(satellite, "agent_standing", lambda label: asked.append(label))
    with caplog.at_level(logging.WARNING):
        made = tray_pressable(brain, make)
        assert wait_for(lambda: len(asked) == 3)
    state = made._app_state()
    assert state.at_logon is True and state.reason != "background_off"
    made._menu_chosen("at_logon")
    assert os.path.exists(satellite.NO_LOGON_MARK)
    assert "background" not in caplog.text


def test_making_the_satellite_asks_nothing_about_login_items_and_the_first_look_follows_the_icon(brain, make,
                                                                                               background,
                                                                                               monkeypatch):
    # The first look was made before the icon existed: three calls into macOS which no Mac has
    # ever run, with nothing to bound them, on the way of every start.
    asked = []
    background[LOGON] = "off"
    monkeypatch.setattr(satellite, "agent_standing", lambda label: asked.append(label) or background[label])
    made = make(start=False, tray=FakeTray, satellite={"trigger": "push_to_talk"})
    assert asked == [] and made.tray is not None
    # Its first state is as his own choice has it, with nothing said to be wrong with the background.
    assert made.tray.first_state.at_logon is True and made._app_state().reason != "background_off"
    make.begin(made)
    # Then, on a thread of its own, at once and not a look's wait later (which here is a thousand seconds).
    assert wait_for(lambda: made._app_state().reason == "background_off" and made._app_state().at_logon is False)
    assert asked == [LOGON, START, UPDATE]
    # The icon is told, to draw the tick and the line.
    assert wait_for(lambda: made.tray.changes)


def test_a_look_at_login_items_which_never_comes_back_costs_only_its_own_line(brain, make, background, monkeypatch):
    # A Mac whose Nova never showed: no icon, no shortcut, no line in the log, and a live
    # process, so nothing started another.
    never, entered, satellites = threading.Event(), threading.Event(), []

    def hangs(label):
        entered.set()
        never.wait()

    monkeypatch.setattr(satellite, "agent_standing", hangs)
    # Made on a thread of the test's, so that one which waits on the look fails here, not for good.
    making = threading.Thread(target=lambda: satellites.append(tray_pressable(brain, make)), daemon=True)
    making.start()
    try:
        making.join(10)
        assert satellites, "Nova didn't start while macOS was being asked about Login Items"
        (made,) = satellites
        assert entered.wait(5)
        # Everything else is as ever: the icon, a press heard, and Quit.
        state = made._app_state()
        assert state.connected is True and state.at_logon is True and state.reason != "background_off"
        made._pressed()
        assert wait_for(lambda: brain.recordings())
        brain.say("stop_listening")
        made._menu_chosen("quit")
        assert wait_for(lambda: made.exited == [satellite.QUIT_CODE])
    finally:
        never.set()
        making.join(10)


def test_nothing_is_asked_about_the_background_off_a_mac(brain, make, pc, monkeypatch):
    monkeypatch.setattr(satellite, "agent_standing", lambda label: pytest.fail("asked off a Mac"))
    made = tray_pressable(brain, make)
    assert made._app_state().reason != "background_off"


def test_power_at_a_mac_answers_then_acts(brain, make, mac, monkeypatch, caplog):
    acted, sent = [], []

    def act(kind):
        # What the satellite had sent by then: the chime has to be able to play before a shut down.
        acted.append((kind, list(sent)))
        if kind == "off":
            raise subprocess.CalledProcessError(1, ["osascript"], output="private")

    monkeypatch.setattr(satellite.mac_power, "act", act)
    monkeypatch.setattr(satellite.mac_power, "may_control", lambda: True)
    made = pressable(brain, make)
    send = made.link.send

    def sending(kind, *payload, **fields):
        if kind == "computer_done":
            sent.append(fields["id"])
        return send(kind, *payload, **fields)

    made.link.send = sending
    assert ask_computer(brain, "computer-1", action="power", kind="sleep") == {
        "type": "computer_done", "id": "computer-1", "said": "Done."}
    assert wait_for(lambda: acted)
    assert acted == [("sleep", ["computer-1"])]
    # A failure once it has answered is logged by its type alone.
    with caplog.at_level(logging.WARNING):
        assert ask_computer(brain, "computer-2", action="power", kind="off")["said"] == "Done."
        assert wait_for(lambda: len(acted) == 2)
        assert wait_for(lambda: "CalledProcessError" in caplog.text)
    assert "private" not in caplog.text
    # A kind which isn't one is refused, with nothing left to do.
    for id, kind in (("computer-3", "on"), ("computer-4", None), ("computer-5", "status")):
        assert ask_computer(brain, id, action="power", kind=kind)["error"] == satellite.CANT_DO
        assert made._on_computer("power", {"kind": kind}) == ({"error": satellite.CANT_DO}, None)
    assert len(acted) == 2


def test_a_refused_shut_down_is_said_and_not_done(brain, make, mac, monkeypatch):
    acted, allowed, looked = [], [False], []

    def may_control():
        looked.append(True)
        return allowed[0]

    monkeypatch.setattr(satellite.mac_power, "act", acted.append)
    monkeypatch.setattr(satellite.mac_power, "may_control", may_control)
    made = pressable(brain, make)
    # Without Automation of System Events: the check says why, before any chime, and nothing is done.
    said = {"off": "I'm not allowed to shut the Mac down yet. Allow Nova in System Settings, Privacy and Security, "
                   "Automation.",
            "restart": "I'm not allowed to restart the Mac yet. Allow Nova in System Settings, Privacy and Security, "
                       "Automation."}
    for kind in ("off", "restart"):
        assert made._on_computer("power", {"kind": kind, "check": True}) == ({"error": said[kind]}, None)
    assert len(looked) == 2
    # A look which got no answer in time is not told as a permission he hasn't given: macOS may
    # be asking him there and then, or only be slow.
    allowed[0] = None
    for kind in ("off", "restart"):
        assert made._on_computer("power", {"kind": kind, "check": True}) == (
            {"error": "The Mac didn't answer. If it is asking whether Nova may control System Events, allow it, "
                      "then say that again."}, None)
    assert acted == []
    del looked[2:]
    # The rest don't go through System Events, so aren't asked about it.
    assert made._on_computer("power", {"kind": "sleep", "check": True}) == ({"said": "Done."}, None)
    answer, then = made._on_computer("power", {"kind": "sleep"})
    assert answer == {"said": "Done."} and then is not None and len(looked) == 2
    # Allowed, the check alone does nothing; the real one, after the chime, isn't checked again
    # and does it once answered.
    allowed[0] = True
    assert made._on_computer("power", {"kind": "off", "check": True}) == ({"said": "Done."}, None)
    assert len(looked) == 3
    answer, then = made._on_computer("power", {"kind": "off"})
    assert answer == {"said": "Done."} and acted == [] and len(looked) == 3
    then()
    assert acted == ["off"]


def test_power_off_a_mac_cant_be_done(brain, make, pc, monkeypatch):
    # Not on a Mac - on Windows, whose power is HASS.Agent's, or the Pi - nothing is done.
    acted = []
    monkeypatch.setattr(satellite.mac_power, "act", acted.append)
    made = pressable(brain, make)
    assert ask_computer(brain, "computer-1", action="power", kind="off")["error"] == satellite.CANT_DO
    assert made._on_computer("power", {"kind": "off"}) == ({"error": satellite.CANT_DO}, None)
    monkeypatch.setattr(satellite, "_on_windows", lambda: False)
    assert ask_computer(brain, "computer-2", action="power", kind="lock")["error"] == satellite.CANT_DO
    # Refused with nothing left to do after the answer.
    assert made._on_computer("power", {"kind": "lock"}) == ({"error": satellite.CANT_DO}, None)
    assert acted == []


def test_the_mac_tray_has_its_icons_and_start_at_login(brain, make, mac):
    made = tray_pressable(brain, make)
    assert made.tray.icons == satellite.MAC_ICONS_FOLDER
    assert made.tray.icons.endswith(os.path.join("scripts", "mac", "icons"))
    assert made.tray.icon_files == MAC_ICON_FILES
    assert all(os.path.isfile(os.path.join(made.tray.icons, name)) for name in MAC_ICON_FILES.values())
    state = made.tray.first_state
    assert state.mac is True and state.shortcut == "\u2303\u2325N"


def test_an_unavailable_touch_id_is_closed_and_not_offered(brain, make, mac, monkeypatch):
    monkeypatch.setattr(satellite, "TouchID", NoTouchID)
    made = pressable(brain, make)
    assert brain.hellos[-1]["approves"] is False and made.hello is None
    assert FakeTouchID.made[-1].closed


def test_a_touch_id_answer_to_a_withdrawn_approval_is_not_sent(brain, make, mac):
    made = pressable(brain, make)
    touch_id = made.hello
    touch_id.withdrawn = lambda id: True
    brain.say("approval", id="approval-1", description="Remove 'Gym'")
    assert wait_for(lambda: touch_id.asked)
    # Once the approval's thread has finished, so nothing could still be on its way.
    assert wait_for(lambda: not [each for each in threading.enumerate() if each.name == "approval"])
    assert brain.messages("approval_answer") == []


def test_no_mac_parts_on_a_wake_word_satellite(brain, make, mac, monkeypatch):
    FakeTray.made, FakeScreenOrb.made = [], []
    monkeypatch.setattr(satellite, "ScreenOrb", FakeScreenOrb)
    made = make(tray=FakeTray)
    assert wait_for(lambda: connected(made))
    # Only a pressed satellite has an icon, an orb and Now Playing - as on Windows.
    assert made.tray is None and made.orb is None and made.media is None
    assert FakeTray.made == [] and FakeScreenOrb.made == [] and FakeMacMedia.made == []


def test_no_mac_parts_on_linux(brain, make, mac, monkeypatch):
    monkeypatch.setattr(satellite, "_on_mac", lambda: False)
    FakeScreenOrb.made = []
    monkeypatch.setattr(satellite, "ScreenOrb", FakeScreenOrb)
    made = pressable(brain, make)
    hello = brain.hellos[-1]
    assert hello["opens"] is False and hello["system_volume"] is False and hello["approves"] is False
    assert made.tray is None and made.orb is None and made.system_volume is None and made.hello is None
    assert FakeMacMedia.made == [] and FakeTouchID.made == [] and FakeScreenOrb.made == []
    assert made._windows_api is None and made._apps_api is None
    assert mac.apps.built == 0 and brain.messages("apps") == []


def test_not_here_says_computer():
    assert satellite.NOT_HERE == "That's not on this computer any more."


def test_on_a_mac_the_satellite_runs_beside_appkit(monkeypatch):
    calls = []

    def run(make, on_reopen, terminate_code, on_terminate):
        calls.append((make, on_reopen, terminate_code, on_terminate))
        return 10

    made = object()
    monkeypatch.setattr(satellite.mac_main, "run", run)
    monkeypatch.setattr(satellite, "Config", lambda: "config")
    monkeypatch.setattr(satellite, "Satellite", lambda config: (made, config))
    assert satellite._run_on_mac() == 10
    assert calls[0][0]() == (made, "config")
    # macOS ending the app is a Quit, so the launcher ends rather than starting it again.
    assert calls[0][2] == satellite.QUIT_CODE
    # And where macOS itself asked, the satellite is told the stop is the user's Quit.
    told = []
    calls[0][3](types.SimpleNamespace(quitting=lambda: told.append("quitting")))
    assert told == ["quitting"]


def test_opening_the_app_again_opens_the_page_off_the_main_thread(monkeypatch):
    calls = []
    monkeypatch.setattr(satellite.mac_main, "run", lambda make, on_reopen, **kwargs: calls.append(on_reopen) or 0)
    satellite._run_on_mac()
    let_go = threading.Event()
    opened = []

    class Made:
        def _open_page(self):
            opened.append(threading.current_thread())
            # As slow as an open which waits for the Mac: the reopen mustn't wait for it.
            let_go.wait(5)

    started = time.monotonic()
    calls[0](Made())
    assert time.monotonic() - started < 1
    assert wait_for(lambda: opened)
    let_go.set()
    assert opened[0] is not threading.current_thread() and opened[0].name == "reopen" and opened[0].daemon


# Away from home - see docs/decisions/0041, "The Mac tells the brain whether it is at home"

@pytest.fixture
def where(monkeypatch):
    """
    Where the computer would send from toward its home network - at home, on the documentation
    range the tests take for it, until a test moves it.
    """
    place = types.SimpleNamespace(source="192.0.2.20", asked=[])

    def source_address(host):
        place.asked.append(host)
        return place.source

    monkeypatch.setattr(satellite.whereabouts, "source_address", source_address)
    return place


def told_home(brain):
    return [message["home"] for message in brain.messages("at_home")]


def test_at_home_is_told_on_each_connection(brain, make, mac, where, monkeypatch):
    monkeypatch.setattr(satellite, "machine_kind", lambda: "mac")
    made = pressable(brain, make)
    # Nothing is known, so nothing is said, until the brain says what home is.
    brain.say("state", volumes={}, muted=False, app={"home_network": "192.0.2.0/24"})
    assert wait_for(lambda: told_home(brain) == [True])
    assert where.asked[0] == "192.0.2.1"
    # The brain goes, and comes back as a new one which has heard nothing: it is told at once, though
    # nothing has changed - and long before the next look.
    brain.received.clear()
    brain.sockets[-1].shutdown(socket.SHUT_RDWR)
    assert wait_for(lambda: len(brain.hellos) == 2 and connected(made))
    assert wait_for(lambda: told_home(brain) == [True])
    # Moved off the home network, with the next connection, it's told it is away.
    where.source = "100.101.1.2"
    brain.sockets[-1].shutdown(socket.SHUT_RDWR)
    assert wait_for(lambda: len(brain.hellos) == 3 and connected(made))
    assert wait_for(lambda: told_home(brain) == [True, False])


def test_a_change_of_network_is_told_within_one_look(brain, make, mac, where, monkeypatch):
    monkeypatch.setattr(satellite, "machine_kind", lambda: "mac")
    monkeypatch.setattr(satellite, "WHEREABOUTS_EVERY", 0.05)
    pressable(brain, make)
    brain.say("state", volumes={}, muted=False, app={"home_network": "192.0.2.0/24"})
    assert wait_for(lambda: told_home(brain) == [True])
    # Each look which finds it as it was says nothing more.
    looks = len(where.asked)
    assert wait_for(lambda: len(where.asked) >= looks + 3)
    assert told_home(brain) == [True]
    # The Mac goes to a café, with no new connection to the brain - Tailscale keeps it.
    where.source = "198.51.100.7"
    assert wait_for(lambda: told_home(brain) == [True, False])
    where.source = "192.0.2.20"
    assert wait_for(lambda: told_home(brain) == [True, False, True])


def test_a_mac_away_from_home_shows_it_and_points_at_tailscale_when_the_brain_doesnt_answer(brain, make, mac,
                                                                                            where, monkeypatch):
    # The brain was told, and nothing on the Mac showed what it had been told.
    monkeypatch.setattr(satellite, "machine_kind", lambda: "mac")
    monkeypatch.setattr(satellite, "WHEREABOUTS_EVERY", 0.05)
    made = tray_pressable(brain, make)
    # With the page's address, as without it the menu says that instead.
    brain.say("state", volumes={}, muted=False, app={"home_network": "192.0.2.0/24", "page": "https://nova.example"})
    assert wait_for(lambda: told_home(brain) == [True])
    assert wait_for(lambda: made._app_state().reason is None)
    told = len(made.tray.changes)
    where.source = "198.51.100.7"
    assert wait_for(lambda: told_home(brain) == [True, False])
    assert wait_for(lambda: made._app_state().reason == "away" and len(made.tray.changes) > told)

    # With no answer from away, Tailscale is the first thing to look at - which the Mac goes
    # on knowing with no brain to tell.
    brain.drop()
    assert wait_for(lambda: made._app_state().reason == "no_answer_away")
    where.source = "192.0.2.20"
    assert wait_for(lambda: made._app_state().reason == "no_answer")


def test_a_bad_home_network_is_logged_once_and_the_last_kept(brain, make, mac, where, monkeypatch, caplog):
    monkeypatch.setattr(satellite, "machine_kind", lambda: "mac")
    made = pressable(brain, make)
    brain.say("state", volumes={}, muted=False, app={"home_network": "192.0.2.0/24"})
    assert wait_for(lambda: told_home(brain) == [True])
    with caplog.at_level(logging.WARNING):
        for _ in range(3):
            brain.say("state", volumes={}, muted=False, app={"home_network": "home", "mic_mute_minutes": 7})
        assert wait_for(lambda: made._mic_minutes == 7)
    assert len(app_warnings(caplog, "home_network")) == 1
    assert [str(network) for network in made._home_networks] == ["192.0.2.0/24"]


def test_a_pc_never_tells_its_whereabouts(brain, make, pc, where):
    made = pressable(brain, make)
    brain.say("state", volumes={}, muted=False, app={"home_network": "192.0.2.0/24", "mic_mute_minutes": 7})
    assert wait_for(lambda: made._mic_minutes == 7)
    brain.sockets[-1].shutdown(socket.SHUT_RDWR)
    assert wait_for(lambda: len(brain.hellos) == 2 and connected(made))
    time.sleep(0.2)
    assert brain.messages("at_home") == [] and where.asked == []


def test_a_home_network_no_longer_known_is_told_as_home(brain, make, mac, where, monkeypatch):
    monkeypatch.setattr(satellite, "machine_kind", lambda: "mac")
    pressable(brain, make)
    # Away before the home network is known, as the look it starts can come before the test's next line - and
    # the one after that only in half a minute.
    where.source = "198.51.100.7"
    brain.say("state", volumes={}, muted=False, app={"home_network": "192.0.2.0/24"})
    assert wait_for(lambda: told_home(brain) == [False])
    # The brain now knows no home network: the Mac mustn't be left away until it next connects.
    brain.say("state", volumes={}, muted=False, app={"home_network": ""})
    assert wait_for(lambda: told_home(brain) == [False, True])


def test_no_route_on_every_look_is_told_once_and_the_thread_lives(brain, make, mac, where, monkeypatch):
    monkeypatch.setattr(satellite, "machine_kind", lambda: "mac")
    monkeypatch.setattr(satellite, "WHEREABOUTS_EVERY", 0.05)
    pressable(brain, make)
    where.source = None
    brain.say("state", volumes={}, muted=False, app={"home_network": "192.0.2.0/24"})
    # No route toward home is away (see whereabouts.at_home) - said once, not at every look.
    assert wait_for(lambda: told_home(brain) == [False])
    looks = len(where.asked)
    assert wait_for(lambda: len(where.asked) >= looks + 3)
    assert told_home(brain) == [False]
    # Still looking: home again is heard.
    where.source = "192.0.2.20"
    assert wait_for(lambda: told_home(brain) == [False, True])


# Updates - see docs/decisions/0040, "update once, everything updates". The running
# commit, the one the brain offers and one after that.
OLD = "1" * 40
NEW = "2" * 40
NEWER = "3" * 40


class FakeInstalls(list):
    """Stands in for install_bundle and install_zip: keeps what each was given, as it ran."""

    def __init__(self, brain):
        super().__init__()
        self.brain = brain
        # Raised by the next install, if set.
        self.refuse = None

    def _ran(self, entry, folder, version):
        # What the brain had been told, and what was noted as begun, by the time it ran.
        entry["told"] = wait_for(lambda: self.brain.messages("update_installing"), 1)
        entry["pending"] = UpdateState(folder)._read("pending.json")
        self.append(entry)
        if self.refuse is not None:
            raise self.refuse

    def bundle(self, project, folder, version, archive, run=None):
        self._ran({"format": "bundle", "folder": folder, "version": version, "archive": archive}, folder, version)

    def zip(self, project, folder, version, previous, archive, run=None):
        self._ran({"format": "zip", "folder": folder, "version": version, "previous": previous,
                   "archive": archive}, folder, version)

    def mac_zip(self, project, folder, version, previous, archive, run=None):
        self._ran({"format": "mac zip", "folder": folder, "version": version, "previous": previous,
                   "archive": archive}, folder, version)


@pytest.fixture
def updates(brain, monkeypatch):
    """Has satellites run commit OLD and update by bundle, and gives what they installed."""
    installs = FakeInstalls(brain)
    monkeypatch.setattr(satellite.code_version, "running_version", lambda: OLD)
    monkeypatch.setattr(satellite.code_version, "update_format", lambda: "bundle")
    monkeypatch.setattr(satellite, "install_bundle", installs.bundle)
    monkeypatch.setattr(satellite, "install_zip", installs.zip)
    monkeypatch.setattr(satellite, "install_mac_zip", installs.mac_zip)
    monkeypatch.setattr(satellite, "UPDATE_LOOK", 0.02)
    # Can't tell, unless a test says - so none looks at the real systemd.
    monkeypatch.setattr(satellite, "installer_running", lambda fmt, version: None)
    return installs


def archive_of(size, seed=1):
    return bytes((i * 7 + seed) % 256 for i in range(size))


def send_update(brain, version, archive, update_id="u1", retry=False, fmt="bundle", upto=None, tamper=False,
                end=True):
    """Sends an update as the brain does, proved for the satellite's latest connection."""
    satellite_nonce, brain_nonce = brain.hellos[-1]["nonces"]
    proof = protocol.update_proof(PASSWORD, satellite_nonce, brain_nonce, version, fmt, archive)
    if tamper:
        archive = bytes([archive[0] ^ 1]) + archive[1:]
    pieces = [archive[i:i + protocol.UPDATE_CHUNK] for i in range(0, len(archive), protocol.UPDATE_CHUNK)]
    brain.say("update_offer", id=update_id, version=version, format=fmt, size=len(archive), chunks=len(pieces),
              proof=proof, retry=retry)
    for index, piece in enumerate(pieces[:upto]):
        brain.say("update_chunk", piece, id=update_id, index=index)
    if end:
        brain.say("update_end", id=update_id)


def updatable(brain, make, **sections):
    made = make(**sections)
    assert wait_for(lambda: connected(made))
    return made


def results(brain):
    return [{key: value for key, value in message.items() if key != "type"} for message in brain.messages("update_result")]


def test_the_update_folder_is_in_the_data_folder():
    # The folder UpdateState, the installers and their helpers all share - install.ps1's $data\update on the PC.
    assert satellite.UPDATE_FOLDER == os.path.join(paths.DATA_DIR, "update")


def test_the_hello_says_the_satellites_commit(brain, make, updates):
    updatable(brain, make)
    hello = brain.hellos[0]
    assert (hello["version"], hello["updates"], hello["update_format"]) == (OLD, True, "bundle")


def test_a_verified_update_installs_once_free(brain, make, updates, tmp_path):
    made = updatable(brain, make)
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=1.0, kind="reply", paused=False)
    assert wait_for(lambda: made._busy() == "speaking")
    archive = archive_of(protocol.UPDATE_CHUNK + 10)
    send_update(brain, NEW, archive)
    time.sleep(0.3)
    # Not while Nova speaks.
    assert updates == [] and brain.messages("update_installing") == []
    brain.say("stream_end", id="reply-1")
    assert wait_for(lambda: updates)
    assert brain.messages("update_installing") == [{"type": "update_installing", "version": NEW}]
    [installed] = updates
    # The brain told it was installing, and the update noted as begun, before the installer ran.
    assert installed["told"] is True
    assert installed["pending"]["version"] == NEW and installed["pending"]["previous"] == OLD
    # The archive compared first: an assert on a quarter of a megabyte which failed would have pytest work
    # out how it differs, which can run for hours.
    same = installed["archive"] == archive
    assert (installed["format"], installed["version"], same) == ("bundle", NEW, True)
    assert installed["folder"] == str(tmp_path / "update")
    assert results(brain) == []


def test_a_zip_update_is_given_the_version_it_replaces(brain, make, updates, monkeypatch):
    monkeypatch.setattr(satellite.code_version, "update_format", lambda: "zip")
    updatable(brain, make)
    send_update(brain, NEW, archive_of(100), fmt="zip")
    assert wait_for(lambda: updates)
    assert (updates[0]["format"], updates[0]["version"], updates[0]["previous"]) == ("zip", NEW, OLD)


def test_a_mac_installs_a_zip_through_its_agent(brain, make, updates, monkeypatch):
    monkeypatch.setattr(satellite.code_version, "update_format", lambda: "zip")
    monkeypatch.setattr(satellite, "_on_mac", lambda: True)
    updatable(brain, make)
    send_update(brain, NEW, archive_of(100), fmt="zip")
    assert wait_for(lambda: updates)
    # Only the agent's installer ran, not the PC's.
    assert [(u["format"], u["version"], u["previous"]) for u in updates] == [("mac zip", NEW, OLD)]


def test_music_doesnt_hold_an_update_back(brain, make, updates):
    made = updatable(brain, make)
    brain.say("play_stream", id="song-1", rate=44100, channels=2, volume=1.0, kind="music", paused=False)
    assert wait_for(lambda: "song-1" in made._playing)
    send_update(brain, NEW, archive_of(100))
    assert wait_for(lambda: updates)
    assert made._busy() is None


def test_what_holds_an_update_back(make, updates):
    made = make(start=False)
    assert made._busy() is None
    made._recording = satellite._Recording("wake-1")
    assert made._busy() == "recording"
    made._recording = None
    # The brain working on what was said, before the reply comes.
    made._turn_open = True
    assert made._busy() == "thinking"
    made._turn_open = False
    made._conversing = True
    assert made._busy() == "conversation"
    made._conversing = False
    made._approving = 1
    assert made._busy() == "approval"
    made._approving = 0
    made.ringer = types.SimpleNamespace(ringing=True)
    assert made._busy() == "ringing"


def test_an_approval_holds_an_update_back_while_it_is_asked(brain, make, hello, updates):
    made = pressable(brain, make)
    seen = []
    made.hello.ask = lambda id, description: seen.append(made._busy()) or True
    brain.say("approval", id="approval-1", description="Remove 'Gym'")
    assert wait_for(lambda: brain.messages("approval_answer"))
    assert seen == ["approval"] and made._busy() is None


def test_a_refused_update_is_reported_and_not_installed(brain, make, updates):
    updatable(brain, make)
    send_update(brain, NEW, archive_of(100), tamper=True)
    assert wait_for(lambda: results(brain))
    assert results(brain) == [{"version": NEW, "ok": False, "error": NOT_FROM_THE_BRAIN}]
    time.sleep(0.1)
    assert updates == [] and brain.messages("update_installing") == []


def test_an_offer_to_a_satellite_which_cant_update_is_answered(brain, make, updates, monkeypatch):
    monkeypatch.setattr(satellite.code_version, "update_format", lambda: None)
    updatable(brain, make)
    send_update(brain, NEW, archive_of(100))
    assert wait_for(lambda: results(brain))
    assert results(brain) == [{"version": NEW, "ok": False, "error": WRONG_FORMAT}]
    assert updates == []


def test_the_mac_satellite_says_its_update_format(brain, make, mac, monkeypatch):
    # The Mac is asked like any other machine, so it says what its install takes.
    monkeypatch.setattr(satellite.code_version, "running_version", lambda: OLD)
    monkeypatch.setattr(satellite.code_version, "update_format", lambda: "zip")
    pressable(brain, make)
    assert brain.hellos[-1]["update_format"] == "zip"


def test_a_mac_which_cant_update_says_so(brain, make, mac, updates, monkeypatch):
    monkeypatch.setattr(satellite.code_version, "update_format", lambda: None)
    pressable(brain, make)
    hello = brain.hellos[-1]
    # It says its commit all the same, so the settings page can show it.
    assert (hello["version"], hello["updates"], hello["update_format"]) == (OLD, False, None)
    send_update(brain, NEW, archive_of(100))
    assert wait_for(lambda: results(brain))
    assert results(brain) == [{"version": NEW, "ok": False, "error": WRONG_FORMAT}]
    assert updates == []


def failed_before(tmp_path, needs_you=True):
    """Writes failed.json for NEW as the installers' scripts do: the whole result."""
    result = {"version": NEW, "ok": False, "error": "There are changes on the Pi that aren't in git."}
    if needs_you:
        result["needs_you"] = [{"why": "Local changes.", "command": "git -C ~/Home-Assistant status"}]
    (tmp_path / "update").mkdir(exist_ok=True)
    (tmp_path / "update" / "failed.json").write_text(json.dumps(result))
    return result


def test_a_version_that_failed_before_is_answered_not_installed(brain, make, updates, tmp_path):
    failed = failed_before(tmp_path)
    updatable(brain, make)
    send_update(brain, NEW, archive_of(100))
    assert wait_for(lambda: results(brain))
    # The whole result, so a needs-you keeps its command.
    assert results(brain) == [failed]
    time.sleep(0.1)
    assert updates == []


NOT_RECONNECTED = "The new code didn't reconnect to the brain within 3 minutes, so it was taken back."


def test_a_version_taken_back_as_it_didnt_reconnect_is_installed_once_more(brain, make, updates, tmp_path):
    # As the installer's script writes it after a take-back: a machine asleep for part of the wait,
    # or a brain away for those minutes, is no fault of the version's.
    (tmp_path / "update").mkdir()
    (tmp_path / "update" / "failed.json").write_text(json.dumps({"version": NEW, "ok": False,
                                                                 "error": NOT_RECONNECTED}))
    updatable(brain, make)
    send_update(brain, NEW, archive_of(100))
    assert wait_for(lambda: updates)
    assert updates[0]["version"] == NEW and results(brain) == []
    # Once: should this take-back come too, the next offer is answered.
    assert UpdateState(str(tmp_path / "update")).may_try_again(NEW) is False


def test_a_version_which_didnt_reconnect_after_its_one_more_try_is_answered_not_installed(brain, make, updates,
                                                                                         tmp_path):
    (tmp_path / "update").mkdir()
    failed = {"version": NEW, "ok": False, "error": NOT_RECONNECTED}
    (tmp_path / "update" / "failed.json").write_text(json.dumps(failed))
    # The one more try was made, and its take-back wrote failed.json again.
    (tmp_path / "update" / "tried_again.json").write_text(json.dumps({"version": NEW}))
    updatable(brain, make)
    send_update(brain, NEW, archive_of(100))
    assert wait_for(lambda: results(brain))
    assert results(brain) == [failed]
    time.sleep(0.1)
    assert updates == []


def test_a_retry_offer_installs_a_version_that_failed_before(brain, make, updates, tmp_path):
    failed_before(tmp_path)
    updatable(brain, make)
    send_update(brain, NEW, archive_of(100), retry=True)
    assert wait_for(lambda: updates)
    assert updates[0]["version"] == NEW and results(brain) == []


def test_a_transfer_cut_off_installs_nothing(brain, make, updates):
    made = updatable(brain, make)
    first = archive_of(protocol.UPDATE_CHUNK + 10, seed=1)
    send_update(brain, NEW, first, update_id="u1", upto=1, end=False)
    assert wait_for(lambda: made._receiver is not None)
    brain.drop()
    assert wait_for(lambda: not connected(made))
    brain.up = True
    assert wait_for(lambda: connected(made) and len(brain.hellos) == 2)
    # The end of the first, late, on the new connection is no transfer of its own.
    brain.say("update_chunk", first[protocol.UPDATE_CHUNK:], id="u1", index=1)
    brain.say("update_end", id="u1")
    second = archive_of(protocol.UPDATE_CHUNK + 10, seed=2)
    send_update(brain, NEW, second, update_id="u2")
    assert wait_for(lambda: updates)
    time.sleep(0.1)
    assert [installed["archive"] for installed in updates] == [second]
    assert results(brain) == []


def test_an_offer_while_one_installs_is_ignored(brain, make, updates):
    made = updatable(brain, make)
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=1.0, kind="reply", paused=False)
    assert wait_for(lambda: made._busy() == "speaking")
    send_update(brain, NEW, archive_of(100), update_id="u1")
    assert wait_for(lambda: made._installing)
    send_update(brain, NEWER, archive_of(100, seed=3), update_id="u2")
    time.sleep(0.1)
    brain.say("stream_end", id="reply-1")
    assert wait_for(lambda: updates)
    time.sleep(0.2)
    assert [installed["version"] for installed in updates] == [NEW]


def test_an_install_refused_is_noted_and_reported(brain, make, updates, tmp_path):
    updatable(brain, make)
    needs = {"why": "The PC has no update task, so run Nova's installer again on that PC, in the folder Nova's code is in.",
             "command": "powershell -ExecutionPolicy Bypass -File scripts\\windows\\setup.ps1"}
    updates.refuse = InstallRefused("The update task couldn't be started.", needs)
    send_update(brain, NEW, archive_of(100))
    assert wait_for(lambda: results(brain))
    expected = {"version": NEW, "ok": False, "error": "The update task couldn't be started.", "needs_you": [needs]}
    assert results(brain) == [expected]
    state = UpdateState(str(tmp_path / "update"))
    assert wait_for(lambda: state.result_to_send() is None)
    assert state._read("pending.json") is None
    assert state.failed_result(NEW) == expected


def test_an_install_which_breaks_is_reported_and_the_next_can_go(brain, make, updates, caplog):
    made = updatable(brain, make)
    updates.refuse = RuntimeError("disk on fire")
    send_update(brain, NEW, archive_of(100), update_id="u1")
    assert wait_for(lambda: results(brain))
    [result] = results(brain)
    assert result["version"] == NEW and result["ok"] is False and "RuntimeError" in result["error"]
    assert "disk on fire" in caplog.text
    updates.refuse = None
    # The brain is told a moment before the satellite is ready for another.
    assert wait_for(lambda: not made._installing)
    send_update(brain, NEWER, archive_of(100), update_id="u2", retry=True)
    assert wait_for(lambda: len(updates) == 2)


def test_the_new_code_confirms_and_reports_as_it_connects(brain, make, updates, tmp_path):
    state = UpdateState(str(tmp_path / "update"))
    state.begin(OLD, "0" * 40)
    updatable(brain, make)
    assert wait_for(lambda: results(brain))
    assert results(brain) == [{"version": OLD, "ok": True, "needs_you": []}]
    assert (tmp_path / "update" / "confirmed").read_text() == OLD
    assert wait_for(lambda: state.result_to_send() is None)


@pytest.mark.parametrize("elevated", [True, False, None])
def test_a_pc_says_with_the_update_it_confirms_whether_its_update_task_runs_elevated(brain, make, updates, tmp_path,
                                                                                     monkeypatch, caplog, elevated):
    # An install from before updates ran at the ordinary level left the task with highest privileges,
    # which only check_app.ps1 said. A look which fails says nothing, either way.
    from voice_assistant.update_install import ELEVATED_TASK
    caplog.set_level("INFO")
    monkeypatch.setattr(satellite, "_on_windows", lambda: True)
    monkeypatch.setattr(satellite, "update_task_elevated", lambda: elevated)
    UpdateState(str(tmp_path / "update")).begin(OLD, "0" * 40)
    updatable(brain, make)
    assert wait_for(lambda: results(brain))
    assert results(brain) == [{"version": OLD, "ok": True, "needs_you": [ELEVATED_TASK] if elevated else []}]
    assert (tmp_path / "update" / "confirmed").read_text() == OLD
    if elevated is None:
        assert "Couldn't look at the PC's update task" in caplog.text


def test_elsewhere_the_update_task_isnt_looked_at(brain, make, updates, tmp_path, monkeypatch):
    looked = []
    monkeypatch.setattr(satellite, "_on_windows", lambda: False)
    monkeypatch.setattr(satellite, "update_task_elevated", lambda: looked.append(1) or True, raising=False)
    UpdateState(str(tmp_path / "update")).begin(OLD, "0" * 40)
    updatable(brain, make)
    assert wait_for(lambda: results(brain))
    assert results(brain) == [{"version": OLD, "ok": True, "needs_you": []}] and looked == []


def test_a_result_unsent_is_sent_on_the_next_connection(brain, make, updates, tmp_path, monkeypatch):
    state = UpdateState(str(tmp_path / "update"))
    state.note_result({"version": OLD, "ok": True, "needs_you": []})
    refused = []

    class FirstResultLost(satellite.SatelliteLink):
        """A link on which the first update_result doesn't go."""

        def send(self, kind, payload=b"", /, **fields):
            if kind == "update_result" and not refused:
                refused.append(fields)
                return False
            return super().send(kind, payload, **fields)

    monkeypatch.setattr(satellite, "SatelliteLink", FirstResultLost)
    made = updatable(brain, make)
    assert wait_for(lambda: refused)
    time.sleep(0.1)
    # Kept, as the brain never had it.
    assert state.result_to_send() == {"version": OLD, "ok": True, "needs_you": []}
    brain.drop()
    assert wait_for(lambda: not connected(made))
    brain.up = True
    assert wait_for(lambda: results(brain))
    assert results(brain) == [{"version": OLD, "ok": True, "needs_you": []}]
    assert wait_for(lambda: state.result_to_send() is None)


def test_a_second_offer_after_the_hand_off_installs_nothing(brain, make, updates, tmp_path):
    made = updatable(brain, make)
    send_update(brain, NEW, archive_of(100), update_id="u1")
    assert wait_for(lambda: updates)
    # The brain offering it again - from a reconnect before the installer stopped the
    # satellite, say - mustn't start a second install, whose refusal would undo the first.
    send_update(brain, NEW, archive_of(100), update_id="u2")
    time.sleep(0.3)
    assert len(updates) == 1 and results(brain) == [] and made._installing
    assert UpdateState(str(tmp_path / "update"))._read("pending.json")["version"] == NEW


def test_the_satellite_holds_the_installer_off_while_busy_after_the_hand_off(brain, make, updates, tmp_path):
    hold = tmp_path / "update" / "hold"
    # One left by a satellite which stopped while busy is no reason to wait.
    hold.parent.mkdir()
    hold.write_text("speaking")
    made = updatable(brain, make)
    send_update(brain, NEW, archive_of(100))
    assert wait_for(lambda: updates)
    assert wait_for(lambda: not hold.exists())
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=1.0, kind="reply", paused=False)
    assert wait_for(lambda: hold.exists())
    assert hold.read_text() == "speaking"
    brain.say("stream_end", id="reply-1")
    assert wait_for(lambda: not hold.exists())
    assert made._busy() is None


def test_a_hand_off_whose_installer_never_restarts_the_satellite_is_given_up(brain, make, updates, tmp_path,
                                                                             monkeypatch, caplog):
    # The installer took the update over but never stopped the satellite - its helper broke
    # before it did, say - so after the longest an installer can take, the satellite stops
    # waiting for it, tells the brain, and can be updated again.
    monkeypatch.setattr(satellite, "HANDOFF_LONGEST", 0.3, raising=False)
    made = updatable(brain, make)
    send_update(brain, NEW, archive_of(100), update_id="u1")
    assert wait_for(lambda: updates)
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=1.0, kind="reply", paused=False)
    hold = tmp_path / "update" / "hold"
    assert wait_for(lambda: hold.exists())
    assert wait_for(lambda: results(brain), 2)
    expected = {"version": NEW, "ok": False,
                "error": "The installer didn't restart the satellite, so the update didn't happen."}
    assert results(brain) == [expected]
    assert wait_for(lambda: not made._installing)
    # Even while busy, as the installer's own wait for the hold is long over.
    assert not hold.exists()
    state = UpdateState(str(tmp_path / "update"))
    assert state._read("pending.json") is None and state.failed_result(NEW) == expected
    assert "didn't restart the satellite" in caplog.text
    brain.say("stream_end", id="reply-1")
    send_update(brain, NEWER, archive_of(100), update_id="u2")
    assert wait_for(lambda: len(updates) == 2)


def test_a_hand_off_whose_installer_has_ended_is_given_up_after_the_grace(brain, make, updates, tmp_path,
                                                                         monkeypatch, caplog):
    caplog.set_level(logging.INFO, logger="satellite")
    asked = []
    monkeypatch.setattr(satellite, "HANDOFF_ENDED_GRACE", 0.3, raising=False)
    monkeypatch.setattr(satellite, "installer_running", lambda fmt, version: asked.append((fmt, version)) or False)
    made = updatable(brain, make)
    send_update(brain, NEW, archive_of(100))
    assert wait_for(lambda: results(brain), 2)
    assert results(brain) == [{"version": NEW, "ok": False,
                               "error": "The installer didn't restart the satellite, so the update didn't happen."}]
    assert wait_for(lambda: not made._installing)
    assert asked and asked[0] == ("bundle", NEW)
    assert caplog.text.count("installer has ended") == 1
    # The one line says which test gave up and after how long.
    assert "not running for 0 seconds" in caplog.text
    assert UpdateState(str(tmp_path / "update"))._read("pending.json") is None


def test_a_hand_off_whose_installer_ended_is_not_given_up_before_the_grace(brain, make, updates, monkeypatch):
    monkeypatch.setattr(satellite, "HANDOFF_ENDED_GRACE", 30, raising=False)
    monkeypatch.setattr(satellite, "installer_running", lambda fmt, version: False)
    made = updatable(brain, make)
    send_update(brain, NEW, archive_of(100))
    assert wait_for(lambda: updates)
    time.sleep(0.4)
    assert made._installing and results(brain) == []


def test_a_hand_off_whose_installer_is_still_running_is_waited_for(brain, make, updates, monkeypatch):
    monkeypatch.setattr(satellite, "HANDOFF_ENDED_GRACE", 0.1, raising=False)
    monkeypatch.setattr(satellite, "installer_running", lambda fmt, version: True)
    made = updatable(brain, make)
    send_update(brain, NEW, archive_of(100))
    assert wait_for(lambda: updates)
    time.sleep(0.5)
    assert made._installing and results(brain) == []


def test_an_installer_which_is_seen_running_again_restarts_the_grace(brain, make, updates, monkeypatch):
    # A look at the unit between its stop and start must not add up with the one before.
    answers = iter([False, False, True])
    monkeypatch.setattr(satellite, "HANDOFF_ENDED_GRACE", 0.3, raising=False)
    monkeypatch.setattr(satellite, "installer_running", lambda fmt, version: next(answers, True))
    made = updatable(brain, make)
    send_update(brain, NEW, archive_of(100))
    assert wait_for(lambda: updates)
    time.sleep(0.6)
    assert made._installing and results(brain) == []


def test_a_hand_off_whose_installer_cannot_be_checked_waits_for_the_backstop(brain, make, updates, monkeypatch):
    monkeypatch.setattr(satellite, "HANDOFF_ENDED_GRACE", 0.05, raising=False)
    monkeypatch.setattr(satellite, "HANDOFF_LONGEST", 0.5, raising=False)
    monkeypatch.setattr(satellite, "installer_running", lambda fmt, version: None)
    made = updatable(brain, make)
    send_update(brain, NEW, archive_of(100))
    assert wait_for(lambda: updates)
    time.sleep(0.3)
    assert made._installing and results(brain) == []
    assert wait_for(lambda: results(brain), 2)
    assert wait_for(lambda: not made._installing)


def test_a_hand_off_is_given_up_only_long_after_a_slow_install_would_end():
    # A backstop for an installer which died, never for a slow one: the Pi's packages and
    # models come before its 600 second hold, and giving up on a good install which is still
    # going would take it back and block its version.
    assert satellite.HANDOFF_LONGEST >= 60 * 60


def test_a_hand_off_given_up_sends_the_installers_own_result(brain, make, updates, tmp_path, monkeypatch):
    monkeypatch.setattr(satellite, "HANDOFF_LONGEST", 0.3, raising=False)
    made = updatable(brain, make)
    send_update(brain, NEW, archive_of(100))
    assert wait_for(lambda: updates)
    # What an installer which failed, but couldn't restart the satellite, left.
    own = {"version": NEW, "ok": False, "error": "The new code's packages wouldn't install."}
    UpdateState(str(tmp_path / "update")).note_result(own)
    assert wait_for(lambda: results(brain), 2)
    assert results(brain) == [own]
    assert wait_for(lambda: not made._installing)
    state = UpdateState(str(tmp_path / "update"))
    assert state._read("pending.json") is None and state.result_to_send() is None


def test_an_update_waiting_is_given_up_when_the_satellite_stops(brain, make, updates, caplog):
    caplog.set_level(logging.INFO, logger="satellite")
    made = updatable(brain, make)
    brain.say("play_stream", id="reply-1", rate=22050, channels=1, volume=1.0, kind="reply", paused=False)
    assert wait_for(lambda: made._busy() == "speaking")
    send_update(brain, NEW, archive_of(100))
    assert wait_for(lambda: made._installing)
    made.stop()
    assert wait_for(lambda: made.exited)
    assert wait_for(lambda: not made._installing)
    assert updates == [] and "stopping, so update 2222222 wasn't installed" in caplog.text


def test_only_a_results_own_fields_are_sent(brain, make, updates, tmp_path):
    (tmp_path / "update").mkdir()
    (tmp_path / "update" / "result.json").write_text(json.dumps(
        {"version": OLD, "ok": True, "type": "ping", "extra": 1,
         "needs_you": [{"why": "w", "command": "c"}, 5]}))
    updatable(brain, make)
    assert wait_for(lambda: results(brain))
    assert results(brain) == [{"version": OLD, "ok": True, "needs_you": [{"why": "w", "command": "c"}]}]


def test_a_result_which_makes_no_sense_is_dropped_not_sent(brain, make, updates, tmp_path):
    (tmp_path / "update").mkdir()
    (tmp_path / "update" / "result.json").write_text(json.dumps({"ok": "yes"}))
    updatable(brain, make)
    assert wait_for(lambda: not (tmp_path / "update" / "result.json").exists())
    time.sleep(0.1)
    assert results(brain) == []


# Music in Feishin, the music app on the computer - see docs/decisions/0046

class FakeFeishinRemote:
    """Stands in for FeishinRemote, keeping what it was made with and asked - each answered as the test says."""

    made = []

    def __init__(self, user, password, port=4333, connect=None, open_app=None, on_state=None):
        self.user, self.password, self.port = user, password, port
        self.open_app = open_app
        self.on_state = on_state
        self.started = self.stopped = 0
        self.asked = []
        self.answer = (True, None)
        # Set by a test to hold do() until it's let go.
        self.hold = None
        FakeFeishinRemote.made.append(self)

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1

    def do(self, action, **fields):
        self.asked.append((action, fields))
        if self.hold is not None:
            self.hold.wait(5)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


FEISHIN_APP = {"id": "eeeeeeeeeeee", "name": "Feishin", "kind": "app", "target": "shell:AppsFolder\\feishin"}

FEISHIN_STATE = {"song": {"id": "song-1", "title": "Song", "artist": "Band", "album": "Album", "duration": 200.0},
                 "playing": True, "position": 12, "volume": 30, "shuffle": False, "repeat": "off",
                 "queue": ["song-1", "song-2"], "index": 0, "start": 0, "length": 2}


@pytest.fixture
def feishin(monkeypatch):
    """Has satellites make a fake FeishinRemote, with the remote's login in the environment, and gives those made."""
    FakeFeishinRemote.made = []
    monkeypatch.setattr(satellite, "FeishinRemote", FakeFeishinRemote)
    monkeypatch.setenv("FEISHIN_REMOTE_USER", "nova")
    monkeypatch.setenv("FEISHIN_REMOTE_PASSWORD", "a-long-remote-password")
    return FakeFeishinRemote.made


def set_to_feishin(brain, made, on=True):
    """The brain says this satellite plays its music in Feishin, or not, and waits for it to be taken."""
    brain.say("state", volumes={}, muted=False, app={"feishin": on})
    assert wait_for(lambda: (made._feishin is not None) is on)


def feishin_answers(brain):
    return brain.messages("feishin_done")


def ask_feishin(brain, id, **fields):
    brain.say("feishin", id=id, **fields)
    assert wait_for(lambda: any(answer["id"] == id for answer in feishin_answers(brain)))
    return next(answer for answer in feishin_answers(brain) if answer["id"] == id)


def test_hello_says_feishin_only_with_a_password_on_pc_or_mac(brain, make, monkeypatch, feishin):
    # A Pi has no Feishin, password or not.
    made = pressable(brain, make)
    assert brain.hellos[-1]["feishin"] is False
    made.stop()
    assert wait_for(lambda: made.exited)

    # A PC without the remote's password can't drive it.
    monkeypatch.setattr(satellite, "machine_kind", lambda: "pc")
    monkeypatch.delenv("FEISHIN_REMOTE_PASSWORD")
    made = pressable(brain, make)
    assert brain.hellos[-1]["feishin"] is False
    made.stop()
    assert wait_for(lambda: made.exited)

    # A PC or a Mac with it can.
    monkeypatch.setenv("FEISHIN_REMOTE_PASSWORD", "a-long-remote-password")
    for kind in ("pc", "mac"):
        monkeypatch.setattr(satellite, "machine_kind", lambda: kind)
        made = pressable(brain, make)
        assert brain.hellos[-1]["feishin"] is True
        made.stop()
        assert wait_for(lambda: made.exited)
    # And nothing is made until the brain says it plays its music there.
    assert feishin == []


def test_app_setting_starts_and_stops_the_remote(brain, make, pc, feishin, monkeypatch, caplog):
    monkeypatch.setenv("FEISHIN_REMOTE_PORT", "4444")
    made = pressable(brain, make)
    set_to_feishin(brain, made)
    (remote,) = feishin
    assert (remote.user, remote.password, remote.port, remote.started) == ("nova", "a-long-remote-password", 4444, 1)
    # Said again with every state, it's still the one remote.
    set_to_feishin(brain, made)
    brain.say("ping")
    time.sleep(0.1)
    assert len(feishin) == 1 and remote.stopped == 0

    # Back to Nova's own player: stopped. Left out of the app's settings is Nova's too.
    set_to_feishin(brain, made, on=False)
    assert wait_for(lambda: remote.stopped == 1)
    set_to_feishin(brain, made)
    assert len(feishin) == 2 and feishin[1].started == 1
    brain.say("state", volumes={}, muted=False, app={"shortcut": "ctrl+alt+n"})
    assert wait_for(lambda: made._feishin is None and feishin[1].stopped == 1)

    # One which isn't true or false changes nothing, and is logged.
    set_to_feishin(brain, made)
    with caplog.at_level(logging.WARNING):
        brain.say("state", volumes={}, muted=False, app={"feishin": "yes"})
        assert wait_for(lambda: app_warnings(caplog, "feishin"))
    assert made._feishin is feishin[2] and feishin[2].stopped == 0

    # Stopped with the satellite.
    made.stop()
    assert wait_for(lambda: made.exited)
    assert feishin[2].stopped == 1


def test_feishin_is_opened_from_this_computers_list_of_apps(brain, make, pc, feishin, monkeypatch):
    monkeypatch.setattr(satellite, "pc_apps", types.SimpleNamespace(
        catalogue=lambda: [dict(app) for app in PC_APPS + [FEISHIN_APP]]))
    made = pressable(brain, make)
    assert wait_for(lambda: len(made._apps) == 3)
    set_to_feishin(brain, made)
    assert feishin[0].open_app() is True
    assert pc.started == [FEISHIN_APP["target"]]

    # Not on this computer: it can't be opened.
    with made._apps_lock:
        made._apps = {app["id"]: app for app in PC_APPS}
    assert feishin[0].open_app() is False
    assert pc.started == [FEISHIN_APP["target"]]


def test_without_a_password_the_setting_is_let_go(brain, make, pc, feishin, monkeypatch):
    monkeypatch.delenv("FEISHIN_REMOTE_PASSWORD")
    made = pressable(brain, make)
    brain.say("state", volumes={}, muted=False, app={"feishin": True})
    brain.say("ping")
    time.sleep(0.2)
    assert made._feishin is None and feishin == []
    assert ask_feishin(brain, "feishin-1", action="pause") == {
        "type": "feishin_done", "id": "feishin-1", "ok": False, "problem": "failed"}


def test_feishin_message_answers_done_with_the_problem(brain, make, pc, feishin):
    made = pressable(brain, make)
    # Not set to Feishin: nothing is done.
    assert ask_feishin(brain, "feishin-1", action="pause") == {
        "type": "feishin_done", "id": "feishin-1", "ok": False, "problem": "failed"}
    set_to_feishin(brain, made)
    remote = feishin[0]

    # Done, with what the action needs - and only that.
    assert ask_feishin(brain, "feishin-2", action="play_songs", ids=["a", "b"], index=1, position=30, paused=True,
                       extra="dropped") == {"type": "feishin_done", "id": "feishin-2", "ok": True}
    assert remote.asked == [("play_songs", {"ids": ["a", "b"], "index": 1, "position": 30, "paused": True})]

    # Not done, and why.
    remote.answer = (False, "remote_off")
    assert ask_feishin(brain, "feishin-3", action="resume") == {
        "type": "feishin_done", "id": "feishin-3", "ok": False, "problem": "remote_off"}

    # Something which isn't an action of Feishin's is never asked of it, so never opens it.
    assert ask_feishin(brain, "feishin-4", action="eject") == {
        "type": "feishin_done", "id": "feishin-4", "ok": False, "problem": "failed"}
    assert [action for action, _ in remote.asked] == ["play_songs", "resume"]

    # One which fails here is said to have failed.
    remote.answer = RuntimeError("broke")
    assert ask_feishin(brain, "feishin-5", action="next") == {
        "type": "feishin_done", "id": "feishin-5", "ok": False, "problem": "failed"}

    # One which takes a while doesn't hold up the brain's other messages.
    remote.answer = (True, None)
    remote.hold = threading.Event()
    brain.say("feishin", id="feishin-6", action="play_songs", ids=["c"], index=0, position=0)
    assert wait_for(lambda: len(remote.asked) == 4)
    brain.say("state", volumes={"general": 0.25}, muted=False, app={"feishin": True})
    assert wait_for(lambda: made.state.volume("general") == 0.25)
    assert not [answer for answer in feishin_answers(brain) if answer["id"] == "feishin-6"]
    remote.hold.set()
    assert wait_for(lambda: any(answer["id"] == "feishin-6" and answer["ok"] for answer in feishin_answers(brain)))

    # Without an id there's nothing to answer.
    brain.say("feishin", action="pause")
    brain.say("ping")
    time.sleep(0.1)
    assert len(remote.asked) == 4


def test_state_pushed_to_the_brain(brain, make, pc, feishin):
    made = pressable(brain, make)
    set_to_feishin(brain, made)
    remote = feishin[0]
    remote.on_state(FEISHIN_STATE)
    assert wait_for(lambda: brain.messages("feishin_state"))
    # Exactly this, as FeishinRemote measures it against the longest line.
    assert brain.messages("feishin_state") == [{"type": "feishin_state", "state": FEISHIN_STATE}]
    remote.on_state(None)
    assert wait_for(lambda: len(brain.messages("feishin_state")) == 2)
    assert brain.messages("feishin_state")[1] == {"type": "feishin_state", "state": None}
    remote.on_state(FEISHIN_STATE)
    assert wait_for(lambda: len(brain.messages("feishin_state")) == 3)

    # A brain reached again hears it again, though Feishin hasn't changed.
    brain.drop()
    assert wait_for(lambda: not connected(made))
    brain.received.clear()
    brain.up = True
    assert wait_for(lambda: connected(made))
    assert wait_for(lambda: brain.messages("feishin_state"))
    assert brain.messages("feishin_state") == [{"type": "feishin_state", "state": FEISHIN_STATE}]

    # Set back to Nova: the brain hears there's no Feishin, and nothing more of that remote.
    set_to_feishin(brain, made, on=False)
    assert wait_for(lambda: len(brain.messages("feishin_state")) == 2)
    assert brain.messages("feishin_state")[1] == {"type": "feishin_state", "state": None}
    remote.on_state(FEISHIN_STATE)
    brain.say("ping")
    time.sleep(0.1)
    assert len(brain.messages("feishin_state")) == 2


def test_a_feishin_state_too_long_for_a_line_is_never_sent(brain, make, pc, feishin, caplog):
    # The brain takes a line longer than MAX_LINE for a broken link and drops it, and this satellite would send
    # the same again as it reconnects: dropped here instead, and said once.
    made = pressable(brain, make)
    set_to_feishin(brain, made)
    remote = feishin[0]
    long = dict(FEISHIN_STATE, song=dict(FEISHIN_STATE["song"], id="x" * protocol.MAX_LINE))
    with caplog.at_level(logging.WARNING):
        remote.on_state(long)
        remote.on_state(long)
        remote.on_state(FEISHIN_STATE)
        assert wait_for(lambda: brain.messages("feishin_state"))
    assert brain.messages("feishin_state") == [{"type": "feishin_state", "state": FEISHIN_STATE}]
    assert sum("too long" in record.getMessage() for record in caplog.records) == 1
    assert connected(made)


def test_set_to_feishin_shows_no_now_playing_and_sends_no_media_keys(brain, make, windows, feishin, monkeypatch):
    monkeypatch.setattr(satellite, "machine_kind", lambda: "pc")
    made = tray_pressable(brain, make)
    brain.say("now_playing", b"jpeg", state="playing", track="Song", artist="Band", album="Album", cover=True)
    assert wait_for(lambda: made.media.shown)
    assert made._app_state().music is True

    # Set to Feishin: what was shown is cleared, cover and all, and the menu's music is greyed.
    told = len(made.tray.changes)
    set_to_feishin(brain, made)
    assert wait_for(lambda: len(made.media.shown) == 2)
    assert made.media.shown[1] == ("stopped", "", "", "", None)
    assert made._app_state().music is False and len(made.tray.changes) > told
    # The media keys let go, so the Mac sends them to Feishin.
    assert made.media.keys == ["release"]
    # Nothing more of Nova's is shown.
    brain.say("now_playing", state="paused", track="Song", artist="Band", album="Album")
    brain.say("ping")
    time.sleep(0.1)
    assert len(made.media.shown) == 2
    # And no media key, nor the tray's Play / Pause or Next, reaches Nova's music.
    made.media.on_button("pause")
    made._menu_chosen("play_pause")
    made._menu_chosen("next")
    brain.say("ping")
    time.sleep(0.1)
    assert brain.messages("media") == []

    # Back to Nova: as before, the keys taken back.
    set_to_feishin(brain, made, on=False)
    assert made._app_state().music is True and made.media.keys == ["release", "take"]
    brain.say("now_playing", state="playing", track="Other", artist="Band", album="Album")
    assert wait_for(lambda: len(made.media.shown) == 3)
    assert made.media.shown[2][:4] == ("playing", "Other", "Band", "Album")
    made.media.on_button("pause")
    assert wait_for(lambda: brain.messages("media") == [{"type": "media", "action": "pause"}])


def test_a_satellite_knows_every_message_of_the_examples_a_phone_is_held_to(make):
    # tests/test_protocol.py holds the brain to the same file. The handshake and pong are the link's own, and
    # only a phone asks for a wake_file, a Pi having its wake word's model beside it, or goes on a drive, or is asked
    # where it is, to open a journey, to call a number and what another app plays on it.
    with open(os.path.join(os.path.dirname(__file__), "fixtures", "protocol_examples.json"), encoding="utf-8") as file:
        messages = json.load(file)["messages"]
    kinds = {one["type"] for one in messages if one["from"] == "brain"} - {
        "challenge", "ready", "refused", "pong", "wake_file", "drive", "drive_challenge", "drive_longer",
        "where", "open_journey", "player_ask", "player_do", "player_play", "call"}
    assert kinds and kinds <= set(make(start=False)._handlers)
