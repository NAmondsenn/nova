"""
Session Test
Checks one satellite's Nova on the brain: each wake word the satellite hears recorded,
heard and answered through it, its mute and volumes kept and sent to it, and its own
device in Home Assistant - against a fake Pi over a socketpair, which reads what the
brain sends with the real protocol, and stand-ins for Piper and Nemotron. Needs numpy
and soxr installed (as they are on the Pi), and is skipped anywhere they aren't.
"""

import importlib
import json
import logging
import os
import queue
import socket
import sys
import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from types import MethodType, SimpleNamespace

import pytest
import requests

np = pytest.importorskip("numpy")
pytest.importorskip("soxr")

from tests.fake_phone_key import on_an_unlocked_drive
from voice_assistant import clock as clock_module
from voice_assistant import (ha_device, music, network, notes, page_address, paths, protocol, satellite_link,
                             spotify_controller)
from voice_assistant import session as session_module
from voice_assistant.actions import Action
from voice_assistant.approvals import Approvals
from voice_assistant.brain import Brain
from voice_assistant.choices import ChoiceStore
from voice_assistant.clock import Clock
from voice_assistant.config import Config
from voice_assistant.computers import ComputerControl, Computers
from voice_assistant.conversation import NOT_CAUGHT, Reply
from voice_assistant.conversation import ARTICLE_OFFER_NOTE, NOTHING_RINGING
from voice_assistant.session import ARTICLE_OFFER
from voice_assistant.devices import RangLately
from voice_assistant.drive_messages import DriveMessages
from voice_assistant.driving import Driving
from voice_assistant.feishin import FeishinPlayer
from voice_assistant.journeys import JOURNEY_DEFAULTS, Journeys
from voice_assistant.lists import Lists
from voice_assistant.ha_registry import Entry, Snapshot
from voice_assistant.media_watch import MediaWatcher
from voice_assistant.navidrome import NavidromePlayer
from voice_assistant.open_conversation import OpenConversation
from voice_assistant.passkeys import PasskeyStore
from voice_assistant.recording import FRAME, RATE, AudioFeed
from voice_assistant.remote import RemoteSatellite
from voice_assistant.routines import Routines
from voice_assistant.satellite_rooms import SatelliteRooms
from voice_assistant.undo import LastChange
from voice_assistant.vad import LoudnessDetector
from voice_assistant.wake_files import WakeFiles


def wait_for(condition, seconds=5):
    for _ in range(int(seconds / 0.005)):
        if condition():
            return True
        time.sleep(0.005)
    return False


def said(seconds=0.5, before=0.3, after=1.0):
    """
    What a satellite sends for one request, as 16-bit samples: the moment before it was
    woken, the user talking, then quiet.
    """
    return np.concatenate([np.zeros(round(before * RATE)), np.full(round(seconds * RATE), 8000),
                           np.zeros(round(after * RATE))]).astype(np.int16)


class Pi:
    """
    The satellite's end of the connection: keeps everything the brain sends, and plays
    as a satellite would - each of its own sounds finished at once, and each stream
    once it has all been sent, unless the test holds it playing, saying how far it got.
    """

    def __init__(self, sock):
        self.socket = sock
        self.stream = sock.makefile("rwb")
        self.received = []
        self.lock = threading.Lock()
        # Which of the brain's streams, counted from 1, play on until they're stopped -
        # or, with finishes_nothing, every sound and stream, as a satellite which has
        # lost track of them would.
        self.held = set()
        # Which of the satellite's own sounds, by name, play on until they're stopped.
        self.held_sounds = set()
        self.finishes_nothing = False
        # How a feishin request is answered, as feishin_done's fields - None for not at all.
        self.feishin_answer = None
        self._held_ids = set()
        self._streams = 0
        # Whether announcements are refused, as they are while the satellite has them
        # silenced: each ends at once, with none of it played.
        self.refusing = False
        self._refused = set()
        # How much of each stream has arrived, by its id.
        self._samples = {}
        # What the user says each time the brain asks to hear their answer.
        self.answers = []
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            while True:
                message, payload = protocol.receive(self.stream)
                self.received.append((message, payload))
                if message["type"] == "stream_audio":
                    self._samples[message["id"]] = self._samples.get(message["id"], 0) + len(payload) // 2
                self._play(message)
        except (OSError, protocol.ProtocolError):
            pass

    def _play(self, message):
        kind = message["type"]
        if self.finishes_nothing and kind in ("play_sound", "stream_end"):
            return
        if kind in ("play_sound", "play_stream") and self.refusing and message["kind"] == "announcement":
            self._refused.add(message["id"])
            self.say("played", id=message["id"], stopped=False, position=0)
        elif kind == "play_sound" and message["name"] not in self.held_sounds:
            self.say("played", id=message["id"])
        elif kind == "play_stream":
            self._streams += 1
            if self._streams in self.held:
                self._held_ids.add(message["id"])
        elif kind == "stream_end" and message["id"] not in self._held_ids | self._refused:
            self.say("played", id=message["id"], stopped=False, position=self._samples.get(message["id"], 0))
        elif kind == "listen" and self.answers:
            self.send_audio(self.answers.pop(0))
        elif kind == "feishin" and self.feishin_answer is not None:
            self.say("feishin_done", id=message["id"], **self.feishin_answer)

    def say(self, kind, payload=b"", **fields):
        with self.lock:
            protocol.send(self.stream, kind, payload, **fields)

    def wake(self, audio, talked_over=False, pressed=False):
        """Hears the wake word, and sends what's said after it - the moment before it first."""
        self.say("wake", talked_over=talked_over, **({"pressed": True} if pressed else {}))
        self.send_audio(audio)

    def send_audio(self, audio):
        for begin in range(0, len(audio), 1600):
            self.say("audio", audio[begin:begin + 1600].astype("<i2").tobytes())

    def messages(self, kind):
        return [message for message, _ in self.received if message["type"] == kind]

    def go(self):
        try:
            self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.socket.close()


class FakeTranscription:
    """Stands in for speech-to-text listening to one recording, noting what it was given."""

    def __init__(self, text="", imagined=False):
        self.text = text
        self.imagined = imagined
        self.added = []
        self.finished_with = None
        self.finished_how = None
        self.cancelled = False
        self.settled = False

    def add(self, audio):
        self.added.append(audio)

    def finish(self, audio, **how):
        self.finished_with = audio
        self.finished_how = how
        return {"text": self.text, "imagined": self.imagined}

    def words(self):
        # Its text, once it has been given anything to hear - as Nemotron has words only once it has heard some.
        return self.text if self.added else ""

    def settle(self, timeout=None):
        self.settled = True
        return self.text if self.added else ""

    def cancel(self):
        self.cancelled = True


class FakeSpeechToText:
    """Stands in for the brain's Nemotron, hearing in each recording the next of the texts the test gives."""

    loaded = True
    hung = False

    def __init__(self):
        # Each a text - or a FakeTranscription of its own, for words imagined in noise.
        self.texts = []
        self.made = []

    def listen(self):
        text = self.texts.pop(0) if self.texts else ""
        self.made.append(text if isinstance(text, FakeTranscription) else FakeTranscription(text))
        return self.made[-1]


class FakePiper:
    """Stands in for Piper, keeping what it was asked to say."""

    sample_rate = 22050

    def __init__(self):
        self.said = []
        # The speed each was said at, None for Nova's own.
        self.speeds = []

    def stream(self, message, on_start=None, speed=None):
        self.said.append(message)
        self.speeds.append(speed)

        def pieces():
            if on_start:
                on_start()
            yield np.zeros(2205, np.float32)
        return pieces()


class FakeTimeline:
    def __init__(self):
        self.notes = {}
        self.marks = {}

    def mark(self, stage, at=None):
        pass

    def note(self, **notes):
        self.notes.update(notes)


class ScriptedConversation:
    """Stands in for the conversation, answering each thing heard with the next of the replies the test gives."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.started = []
        self.pressed = []
        self.heard = []
        # Whether a lone word was to be ignored, as each thing heard found it - see Conversation.start.
        self.ignore_lone_word = False
        self.lone = []
        # Whether each conversation began heard with no wake word - see Conversation.start.
        self.unwoken = []
        # Whether the last reply was the news, listened after with no question asked - see Conversation.
        self.after_news = False
        self.asked_first = None
        # The same for the day's article, which the session adds after a reply - and how often it noted it said.
        self.after_article = False
        self.articles_given = 0
        self.intents = SimpleNamespace(article_given=self._article_given)
        self.follow_ups, self.max_follow_ups = 0, 3

    def _article_given(self):
        self.articles_given += 1

    def wants_quiet(self, text):
        return False

    def offer_article(self):
        self.asked_first = Action("read_article")

    def drop_question(self):
        self.asked_first = None

    def start(self, ringing=None, talked_over=False, pressed=False, ignore_lone_word=False, unwoken=False):
        self.started.append(talked_over)
        self.pressed.append(pressed)
        self.ignore_lone_word = ignore_lone_word
        self.unwoken.append(unwoken)

    def handle(self, text, follow_up=False, timeline=None, typed=False):
        self.heard.append((text, follow_up))
        self.lone.append(self.ignore_lone_word)
        return self.replies.pop(0)

    def question_may_stand(self):
        return True


class Device:
    """Stands in for the satellite's device in Home Assistant, noting when it's started and stopped."""

    identifier = "nova_bedroom_pi"

    def __init__(self, happened):
        self.happened = happened

    def start(self):
        self.happened.append("started")

    def stop(self):
        self.happened.append("stopped")


@pytest.fixture
def brain(tmp_path, monkeypatch, make_config):
    """What every session shares, with stand-ins for Piper and Nemotron, keeping everything in a temporary folder."""
    monkeypatch.setattr(paths, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(paths, "LOGS_DIR", str(tmp_path))
    monkeypatch.setattr(clock_module, "TIMERS_FILE", str(tmp_path / "timers.json"))
    monkeypatch.setattr(clock_module, "ALARMS_FILE", str(tmp_path / "alarms.json"))
    # Speech told apart by how loud it is, which the made-up recordings here are made for.
    monkeypatch.setattr(session_module, "make_detector", lambda config: LoudnessDetector())
    # No music, unless a test gives some.
    monkeypatch.setattr(session_module, "make_player", lambda config, speaker, volume, spotify_speaker=None, **kwargs: None)
    config = make_config(assistant={"name": "Nova", "wake_word": "Hey Nova"})
    # A satellite rings where it was set, and is in a room of its own, as the Brain's are until
    # Home Assistant says otherwise.
    return SimpleNamespace(config=config, clock=Clock(config=config, start=False), memory=None,
                           rooms=SatelliteRooms(str(tmp_path / "satellite_rooms.json")), computers=Computers(),
                           ring_on=lambda name: name, room_of=lambda name: [name], room_sessions=lambda name: [],
                           ring_choices=lambda name: None, ring_place=lambda said, here: (here, None),
                           spoken_name=lambda name: name, notes_saved_on=lambda: [],
                           names_satellite=lambda said: False,
                           session_for=lambda name: None, connected_sessions=lambda: [],
                           routines=Routines(path=str(tmp_path / "routines.json")), ntfy=None, weather=None,
                           batteries=None, lists=None, pc=None, registry=None, calendar=None, media=None,
                           downloads=None, football=None, news=None, listening=None, wrapped_store=None, usage=None, helper=None,
                           article=None, voice_settings=None,
                           new_music_playlist=None,
                           approvals=None,
                           playlist_changes=None, journeys=None, last_change=LastChange(), find_my_rang=RangLately(),
                           open_conversation=None, plans=None, own_networks="192.0.2.0/24",
                           music_asked_for=lambda satellite, pause=False: None,
                           # No newer app for a phone, unless a test gives one.
                           updates=SimpleNamespace(phone_app=lambda: {}),
                           # Nor a wake word model for it, as on most installs.
                           wake_files=WakeFiles(str(tmp_path / "phone-wake"), None),
                           # Nor a phone on a drive - see _driving.
                           driving=Driving(str(tmp_path / "driving_keys.json"), on_a_drive=lambda name: False,
                                           stop_minutes=lambda: 15),
                           # From the settings alone, as no passkey or page opened is kept here.
                           page_address=lambda: page_address.address(config),
                           tts=FakePiper(), stt=FakeSpeechToText(), sounds_folder=Path(paths.SOUNDS_DIR))


@pytest.fixture
def connect():
    """Connects fake Pis, each a satellite the brain has just let in, and lets them all go after the test."""
    made = []

    def connect(name="bedroom", hostname="bedroom-pi.local", speaker=None, media_controls=False,
                conversations=False, **said):
        ours, theirs = socket.socketpair()
        # Short, so the brain's reading wakes often to check on the satellite.
        ours.settimeout(0.05)
        # One which knows conversations is sent their messages - open listens, and conversation on and off.
        hello = {"name": name, "hostname": hostname, "sample_rate": 48000, "unclean": False, "speaker": speaker,
                 "media_controls": media_controls, "conversations": conversations, **said}
        satellite = RemoteSatellite(satellite_link.Stream(ours), hello)
        pi = Pi(theirs)
        threading.Thread(target=satellite.serve, daemon=True).start()
        made.append((satellite, pi))
        return satellite, pi

    yield connect
    for satellite, pi in made:
        satellite.close()
        pi.go()


@pytest.fixture
def make_session(brain, connect):
    """Makes sessions for the brain - for a new satellite unless one is given - closing them after the test."""
    made = []

    def make(satellite=None):
        made.append(session_module.Session(brain, satellite or connect()[0]))
        return made[-1]

    yield make
    for session in made:
        session.close()


def running(session):
    """Runs a session on a thread of its own, as the brain does."""
    thread = threading.Thread(target=session.run, daemon=True)
    thread.start()
    return thread


# On the brain

def test_the_session_needs_none_of_the_satellites_audio_libraries(monkeypatch):
    # The brain has no microphone or speaker, so no PortAudio for sounddevice to load -
    # and the session used to need it, through the wake word's detector. Imported
    # afresh, with every module of Nova's put back as it was afterwards.
    before = set(sys.modules)
    for name in [name for name in sys.modules if name.partition(".")[0] == "voice_assistant"]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setitem(sys.modules, "sounddevice", None)
    try:
        importlib.import_module("voice_assistant.session")
    finally:
        for name in set(sys.modules) - before:
            if name.partition(".")[0] == "voice_assistant":
                del sys.modules[name]


# Answering the satellite

def test_a_wake_is_recorded_heard_and_answered_through_the_satellite(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    brain.stt.texts = ["What time is it?"]
    thread = running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("allow"))

    # Heard from what the satellite sent, given to speech-to-text as it was recorded.
    transcription = brain.stt.made[0]
    assert len(transcription.added) > 1
    assert np.array_equal(np.concatenate(transcription.added), transcription.finished_with)
    # Answered by the everyday commands, and said through the satellite.
    assert len(brain.tts.said) == 1 and brain.tts.said[0].startswith("It's ")
    kinds = [message["type"] for message, _ in pi.received if message["type"] != "stream_audio"]
    assert kinds == ["silence", "play_sound", "stop_listening", "play_stream", "stream_end", "allow"]
    assert pi.messages("silence")[0]["kind"] == pi.messages("allow")[0]["kind"] == "announcement"
    assert pi.messages("play_sound")[0]["name"] == "listening.wav"
    assert pi.messages("play_stream")[0]["kind"] == "reply" and pi.messages("stream_audio")

    pi.go()
    thread.join(2)
    assert not thread.is_alive()


def test_every_session_changes_playlists_with_the_brains_one(brain, connect, make_session):
    brain.playlist_changes = object()
    assert make_session().actions.playlist_changes is brain.playlist_changes


def test_every_session_undoes_from_the_brains_one_slot(brain, connect, make_session):
    # One "undo that" for the house: a change by voice at one satellite is the last thing done at every other.
    assert make_session().actions.last_change is brain.last_change
    assert make_session().actions.last_change is make_session().actions.last_change


def test_update_yourself_starts_the_brains_update_for_this_satellite(brain, connect, make_session):
    # The brain's update is brain.update; brain.updates is the satellites' versions, which
    # has no start, so a slip between the two would only show once he asked.
    started = []
    brain.update = SimpleNamespace(start=lambda name: started.append(name) or "Updating. I'll be back in a minute.")
    session = make_session(connect(name="kitchen")[0])
    assert session.actions.updater() == {"success": True, "message": "Updating. I'll be back in a minute."}
    assert started == ["kitchen"]


def test_a_timer_set_through_a_satellite_rings_on_it(brain, connect, make_session):
    satellite, pi = connect()
    brain.stt.texts = ["Set a timer for ten minutes."]
    running(make_session(satellite))

    pi.wake(said())
    assert wait_for(lambda: pi.messages("allow"))
    assert len(brain.clock.overview(satellite="bedroom")["timers"]) == 1
    assert brain.clock.overview(satellite="kitchen")["timers"] == []


def test_talking_over_a_follow_up_starts_the_next_turn(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Which room?", listen_again=True),
                                                Reply(say="The kitchen lights are on, and the hall's..."),
                                                Reply(say="Okay."))
    brain.stt.texts = ["Turn the lights on.", "The kitchen.", "Stop."]
    # The answer to the question, said once the brain asks to hear it - and the reply
    # to that plays on until it's talked over.
    pi.answers = [said()]
    pi.held = {2}
    thread = running(session)

    pi.wake(said())
    assert wait_for(lambda: len(pi.messages("play_stream")) == 2)
    pi.wake(said(), talked_over=True)
    assert wait_for(lambda: len(pi.messages("play_stream")) == 3 and pi.messages("allow"))

    assert session.conversation.heard == [("Turn the lights on.", False), ("The kitchen.", True), ("Stop.", False)]
    # The next request knows the last reply was talked over.
    assert session.conversation.started == [False, True]
    # Which was stopped there and then, by its id.
    talked_over = pi.messages("play_stream")[1]["id"]
    assert any(message.get("id") == talked_over for message in pi.messages("stop"))
    assert len(pi.messages("listen")) == 1 and len(pi.messages("allow")) == 1
    pi.go()
    thread.join(2)


def test_a_turn_whose_satellite_goes_ends_quietly(brain, connect, make_session, caplog):
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Okay."))
    brain.stt.texts = ["Turn the"]
    happened = []
    session.device = Device(happened)
    thread = running(session)

    # Gone part way through the request.
    pi.wake(said(after=0))
    assert wait_for(lambda: brain.stt.made and brain.stt.made[0].added)
    pi.go()
    thread.join(3)

    assert not thread.is_alive()
    # Half a request isn't acted on, and nobody's told sorry - there's nobody there.
    assert brain.stt.made[0].cancelled
    assert session.conversation.heard == [] and brain.tts.said == []
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []
    # And Home Assistant shows its device as unavailable.
    assert happened == ["started", "stopped"]


def test_giving_up_without_hearing_anything_is_audible(brain, connect, make_session):
    # Giving up used to be silent, which was easy to take for the assistant still
    # listening, or still thinking.
    satellite, pi = connect()
    session = make_session(satellite)
    # One the satellite is sending, as only that has a recording to stop.
    feed = satellite.listen()
    feed.feed(np.zeros(4 * RATE, np.int16))

    assert session._handle_interaction(feed, timeline=FakeTimeline()) is None
    assert [message["name"] for message in pi.messages("play_sound")] == ["listening.wav", "not_heard.wav"]
    # A false wake word isn't apologised for, only noted.
    assert brain.tts.said == []
    # Speech-to-text, which was ready to listen, is told nothing's coming - and the
    # satellite stops sending.
    assert brain.stt.made[0].cancelled
    assert wait_for(lambda: pi.messages("stop_listening"))


def test_speech_with_no_words_heard_in_it_is_said_so(brain, connect, make_session):
    # Nemotron hears many a lone "Pause." as nothing, and Nova used to say nothing back.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation()
    brain.stt.texts = [""]
    timeline = FakeTimeline()
    feed = AudioFeed()
    feed.feed(said())
    feed.end()

    assert session._handle_interaction(feed, timeline=timeline) is None
    assert brain.tts.said == ["I didn't catch that."]
    assert timeline.notes["outcome"] == "nothing_transcribed"
    assert [message["name"] for message in pi.messages("play_sound")] == ["listening.wav"]
    # Told how the recording ended, so it can hear the words again without the
    # quiet after them - and what to time that on.
    how = brain.stt.made[0].finished_how
    assert how == {"timeline": timeline, "quiet_after": session.thresholds.get("silence_duration", 0.6),
                   "wake_word": "Hey Nova", "misheard": True, "hear_again": True}


def test_only_the_wake_word_heard_is_said_so_rather_than_asked_of_claude(brain, connect, make_session):
    # All Nemotron sometimes hears of "Nova, pause.", even heard again - which
    # Claude could only guess at.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation()
    brain.stt.texts = ["Nova."]
    feed = AudioFeed()
    feed.feed(said())
    feed.end()

    assert session._handle_interaction(feed, timeline=FakeTimeline()) is None
    assert session.conversation.heard == []
    assert brain.tts.said == ["I didn't catch that."]


def test_speech_to_text_failing_is_said_to_have_gone_wrong(brain, connect, make_session):
    # Nemotron failed while listening and again on the whole recording - which isn't
    # the user not being caught, so isn't said to be.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation()
    failed = FakeTranscription("")
    failed.finish = lambda audio, **how: {"text": "", "error": "Failed to decode"}
    brain.stt = SimpleNamespace(listen=lambda: failed)
    timeline = FakeTimeline()
    feed = AudioFeed()
    feed.feed(said())
    feed.end()

    assert session._handle_interaction(feed, timeline=timeline) is None
    assert session.conversation.heard == []
    assert brain.tts.said == ["Sorry, something went wrong there. Try again."]
    assert timeline.notes["outcome"] == "nothing_transcribed"


def test_words_imagined_in_noise_arent_apologised_for(brain, connect, make_session):
    # A cough or the television after a false wake word, heard as "Thank you." -
    # which stays as quiet as a false wake word with nothing in it.
    satellite, pi = connect()
    session = make_session(satellite)
    brain.stt = SimpleNamespace(listen=lambda: FakeTranscription("", imagined=True))
    timeline = FakeTimeline()
    feed = AudioFeed()
    feed.feed(said())
    feed.end()

    assert session._handle_interaction(feed, timeline=timeline) is None
    assert brain.tts.said == []
    assert timeline.notes["outcome"] == "nothing_transcribed"
    assert [message["name"] for message in pi.messages("play_sound")] == ["listening.wav", "not_heard.wav"]


def test_a_pressed_recording_of_words_imagined_in_noise_says_nothing(brain, connect, make_session):
    # A press has no false wake word to blame, and noise heard as words is nothing said.
    satellite, pi = connect()
    session = make_session(satellite)
    brain.stt = SimpleNamespace(listen=lambda: FakeTranscription("", imagined=True))
    timeline = FakeTimeline()
    feed = AudioFeed()
    feed.feed(said())
    feed.end()

    assert session._handle_interaction(feed, timeline=timeline, pressed=True) is None
    assert pi.messages("play_sound") == [] and brain.tts.said == []
    assert timeline.notes["outcome"] == "nothing_transcribed"


def test_speech_to_text_is_given_the_recording_as_its_made(brain, make_session):
    # It used to be given the whole recording once it was over, and on the Pi
    # Moonshine then took 0.83s to work out the words.
    session = make_session()
    session.conversation = ScriptedConversation(Reply())
    brain.stt.texts = ["What time is it?"]
    feed = AudioFeed()
    feed.feed(said())
    feed.end()

    assert session._handle_interaction(feed, timeline=FakeTimeline()) is None
    transcription = brain.stt.made[0]
    assert len(transcription.added) > 1
    # The whole recording too, for it to fall back on.
    assert np.array_equal(np.concatenate(transcription.added), transcription.finished_with)
    assert session.conversation.heard == [("What time is it?", False)]


def test_the_end_of_the_wake_word_sent_before_it_isnt_taken_for_the_user_talking(brain, make_session):
    # The satellite sends the moment before it heard the wake word first, which often
    # holds the end of "Nova". Listened to, that started the recording - and the pause
    # for the listening sound then ended it, with nothing in it but "Nova".
    session = make_session()
    end_of_nova = np.concatenate([np.zeros(round(0.1 * RATE)), np.full(round(0.2 * RATE), 8000)])
    feed = AudioFeed()
    feed.feed(np.concatenate([end_of_nova, said(before=0.8)]).astype(np.int16))
    feed.end()

    session._handle_interaction(feed, timeline=FakeTimeline())
    # All of what the user said, and none of "Nova".
    assert np.count_nonzero(brain.stt.made[0].finished_with) == round(0.5 * RATE)


def test_a_request_run_on_from_the_wake_word_is_heard_whole(brain, make_session):
    # "Hey Nova what time is it" said in one breath has often started on "what" by the
    # time the wake word is heard.
    session = make_session()
    feed = AudioFeed()
    feed.feed(said(seconds=0.8, before=0))
    feed.end()

    session._handle_interaction(feed, timeline=FakeTimeline())
    assert np.count_nonzero(brain.stt.made[0].finished_with) == round(0.8 * RATE)


def test_the_satellite_says_how_much_was_from_before_the_wake_word(brain, connect, make_session):
    # Each end had its own setting, which could drift apart - and a push-to-talk client
    # sends nothing from before. Going by the brain's 0.3 seconds, a quick "Yes" at the
    # very start wasn't listened to at all.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply())
    brain.stt.texts = ["Yes."]
    running(session)

    pi.say("wake", talked_over=False, pre_roll=0)
    pi.send_audio(said(seconds=0.25, before=0))
    assert wait_for(lambda: pi.messages("allow"))
    assert session.conversation.heard == [("Yes.", False)]


def test_an_answer_begun_over_the_listening_sound_is_heard(brain, make_session):
    # The satellite sends an answer from the moment the brain asks for it, with nothing
    # from before - so there's nothing to skip.
    session = make_session()
    session.conversation = ScriptedConversation(Reply())
    brain.stt.texts = ["Yes."]
    feed = AudioFeed()
    feed.feed(said(seconds=0.2, before=0))
    feed.end()

    session._handle_interaction(feed, follow_up=True, timeline=FakeTimeline())
    assert session.conversation.heard == [("Yes.", True)]


def test_speech_to_text_is_let_go_if_the_recording_fails(brain, connect, make_session, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("feed gone")

    satellite, pi = connect()
    session = make_session(satellite)
    monkeypatch.setattr(session_module, "record_until_silence", broken)

    with pytest.raises(RuntimeError):
        # One the satellite is sending, as only that has a recording to stop.
        session._handle_interaction(satellite.listen(), timeline=FakeTimeline())
    assert brain.stt.made[0].cancelled
    assert wait_for(lambda: pi.messages("stop_listening"))


def test_saying_sorry_can_never_fail_in_turn(make_session):
    def broken_speech(message, timeline=None):
        raise RuntimeError("satellite gone")

    session = make_session()
    session._say = broken_speech
    session._apologise()


def test_saying_the_wake_word_over_a_reply_stops_it(connect, make_session):
    # A reply couldn't be talked over, so a fortnight of the calendar - three and a
    # half minutes of it - had to be sat through.
    satellite, pi = connect()
    session = make_session(satellite)
    pi.held = {1}
    timeline, heard_over = FakeTimeline(), []
    saying = threading.Thread(target=lambda: heard_over.append(
        session._say("Today, you've got...", timeline=timeline, listen=True)))
    saying.start()
    assert wait_for(lambda: pi.messages("play_stream"))

    pi.wake(said(), talked_over=True)
    saying.join(2)
    # The next request starts from what was said over it.
    assert heard_over[0]["talked_over"] and isinstance(heard_over[0]["feed"], AudioFeed)
    reply = pi.messages("play_stream")[0]["id"]
    assert wait_for(lambda: any(message.get("id") == reply for message in pi.messages("stop")))
    assert timeline.notes["talked_over"] is True


def test_what_is_left_until_after_the_reply_is_done_once_it_is_said(connect, make_session, monkeypatch):
    session = make_session(connect()[0])
    order = []
    reply = Reply(say="Putting your PC to sleep.", after=[lambda: order.append("press") or {"success": True}])
    monkeypatch.setattr(session, "_say", lambda message, timeline=None, listen=False: order.append("say"))
    session.conversation = ScriptedConversation(reply)
    session._reply_to("go to sleep", follow_up=False, timeline=FakeTimeline())
    assert order == ["say", "press"]


def test_claude_says_a_line_first_through_the_session_and_waits_for_it(connect, make_session, monkeypatch):
    session = make_session(connect()[0])
    spoken = []
    monkeypatch.setattr(session, "_say", lambda message, timeline=None, listen=False: spoken.append((message, listen)))
    # Said without listening for the wake word over it, which returns once it's been said - so the request which
    # follows isn't made until it has - and the answer is still being waited for.
    session.llm.say_first("Let me think about that.")
    assert spoken == [("Let me think about that.", False)] and session.activity == "thinking"
    # And so does the conversation, for "think harder" said in his own words.
    session.conversation.say_first("Let me think about that.")
    assert spoken[1:] == [("Let me think about that.", False)]


def test_after_runs_when_talked_over_or_nothing_is_said(connect, make_session, monkeypatch):
    session = make_session(connect()[0])
    ran = []
    monkeypatch.setattr(session, "_say", lambda message, timeline=None, listen=False: {"talked_over": True})
    after = [lambda: ran.append("press") or {"success": True}]
    session.conversation = ScriptedConversation(Reply(say="Locking.", after=after), Reply(after=after))
    session._reply_to("lock", follow_up=False, timeline=FakeTimeline())
    session._reply_to("lock", follow_up=False, timeline=FakeTimeline())
    assert ran == ["press", "press"]


def test_after_failure_logged_not_raised(connect, make_session, monkeypatch, caplog):
    session = make_session(connect()[0])
    ran = []

    def broken():
        raise RuntimeError("secret detail")

    monkeypatch.setattr(session, "_say", lambda message, timeline=None, listen=False: None)
    session.conversation = ScriptedConversation(Reply(say="Locking.", after=[
        broken, lambda: ran.append("next") or {"success": False, "message": "Couldn't."}]))
    with caplog.at_level(logging.WARNING):
        session._reply_to("lock", follow_up=False, timeline=FakeTimeline())
    assert ran == ["next"]
    assert "RuntimeError" in caplog.text and "secret detail" not in caplog.text


def test_a_wake_word_heard_just_as_the_reply_ends_starts_the_next_request(connect, make_session):
    # Missed as a question finished, the recording of the new request was taken for
    # the answer.
    satellite, pi = connect()
    session = make_session(satellite)
    satellite.wakes.put({"talked_over": False, "feed": AudioFeed()})
    finished = SimpleNamespace(done=True, duration=0.0)

    heard_over = session._heard_over(finished)
    assert heard_over is not None and isinstance(heard_over["feed"], AudioFeed)
    assert satellite.wakes.empty()


def test_what_the_satellite_never_says_has_finished_is_given_up_on(brain, connect, make_session, monkeypatch):
    # The session waited for good - stuck, with its satellite still connected and
    # pinging, so every wake word there got silence.
    monkeypatch.setattr(session_module, "PLAYBACK_SLACK", 0.2)
    satellite, pi = connect()
    pi.finishes_nothing = True
    session = make_session(satellite)
    done = []

    def wait_on_each():
        session._play_sound("listening.wav")
        done.append(session._say("It's sunny.", listen=True))
        session._say("Sorry, something went wrong there. Try again.")
        session._play_announcement(session.speaker.play_file(str(brain.sounds_folder / "announcement_sound.wav"),
                                                             kind="announcement"))
        done.append("all")

    waiting = threading.Thread(target=wait_on_each, daemon=True)
    waiting.start()
    waiting.join(10)
    assert done == [None, "all"]
    # Each is stopped, rather than left playing on the satellite.
    started = {message["id"] for message in pi.messages("play_sound") + pi.messages("play_stream")}
    assert len(started) == 4
    assert wait_for(lambda: started <= {message.get("id") for message in pi.messages("stop")})


def test_a_session_between_wakes_or_playing_a_long_reply_is_moving(brain, connect, make_session):
    # The brain stops telling systemd it's working once a session stops moving - see
    # Brain.last_moved - so one waiting for the next wake word, or saying three and a
    # half minutes of the calendar, mustn't look stuck.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Today, you've got..."))
    brain.stt.texts = ["What's on today?"]
    pi.held = {1}
    made_at = session.moved_at
    running(session)
    assert wait_for(lambda: session.moved_at > made_at)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("play_stream"))
    playing = session.moved_at
    assert wait_for(lambda: session.moved_at > playing)
    pi.say("played", id=pi.messages("play_stream")[0]["id"])
    assert wait_for(lambda: pi.messages("allow"))


def test_a_session_stuck_in_a_turn_stops_moving(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    stuck, let_go = threading.Event(), threading.Event()

    class Stuck(ScriptedConversation):
        def handle(self, text, follow_up=False, timeline=None, typed=False):
            stuck.set()
            let_go.wait(5)
            return Reply()

    session.conversation = Stuck()
    brain.stt.texts = ["What's on today?"]
    running(session)
    pi.wake(said())
    try:
        assert stuck.wait(5)
        moved_at = session.moved_at
        time.sleep(2 * session_module.WAKE_CHECK)
        assert session.moved_at == moved_at
    finally:
        let_go.set()


def test_a_session_stops_moving_while_speech_to_text_has_hung(brain, connect, make_session):
    # Every request was only apologised for, after FINISH_LIMIT, and nothing restarted the
    # brain, which loads it again - see NemotronSpeechToText.hung.
    satellite, pi = connect()
    session = make_session(satellite)
    brain.stt.hung = True
    moved_at = session.moved_at
    running(session)
    time.sleep(3 * session_module.WAKE_CHECK)
    assert session.moved_at == moved_at

    # One finished in the end, so it's getting on again.
    brain.stt.hung = False
    assert wait_for(lambda: session.moved_at > moved_at)


def test_a_long_turn_moves_as_each_of_claudes_replies_comes(make_session, monkeypatch):
    # A routine of slow steps, said to the satellite, looked stuck once it outlasted the
    # watchdog's allowance - see Conversation's progress.
    session = make_session()
    monkeypatch.setattr(session.llm, "process_query",
                        lambda text, **kwargs: {"response": "Paris.", "actions": [], "success": True})
    session.moved_at = moved_at = time.monotonic() - 100
    assert session.conversation.handle("what's the capital of France").say == "Paris."
    assert session.moved_at > moved_at


def test_a_reply_nobody_talks_over_plays_to_the_end(connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    assert session._say("It's sunny.", listen=True) is None
    assert pi.messages("stream_end") and pi.messages("stop") == []


def test_a_wake_word_heard_while_the_reply_was_worked_out_is_answered_instead(brain, connect, make_session):
    # The satellite is already sending what the user says next, so the reply mustn't
    # be said over them - and it counts as talking over it, so "Hey Nova, stop" means
    # don't say it, rather than pausing the music for good.
    satellite, pi = connect()
    session = make_session(satellite)
    pi.wake(said(), talked_over=False)
    assert wait_for(lambda: not satellite.wakes.empty())

    heard_over = session._say("It's sunny.", listen=True)
    assert heard_over["talked_over"] is True and isinstance(heard_over["feed"], AudioFeed)
    assert brain.tts.said == [] and pi.messages("play_stream") == []


def test_talking_over_a_reply_starts_the_next_request_with_the_music_still_held(make_session):
    session = make_session()
    held = []
    session.music = SimpleNamespace(hold=lambda: held.append("hold"), release=lambda: held.append("release"))
    session.conversation = ScriptedConversation()
    heard_over = [{"talked_over": True, "feed": AudioFeed()}, None]
    session._handle_interaction = lambda feed, timeline, pre_roll=None, pressed=False: heard_over.pop(0)

    # Woken over a chime, which isn't talking over a reply.
    session._converse({"talked_over": True, "feed": AudioFeed()})
    # The second request knows the first reply was talked over.
    assert session.conversation.started == [False, True]
    # The music stays paused between the two, rather than coming back for a moment.
    assert held == ["hold", "release"]
    assert session._idle.is_set() and session.activity == "idle"


def _noting_holds(held, *named):
    """Gives each (name, session) music which notes, in held, each hold and release of it."""
    for name, session in named:
        session.music = SimpleNamespace(hold=lambda name=name: held.append(("hold", name)),
                                        release=lambda name=name: held.append(("release", name)))


def test_a_wake_holds_the_music_on_the_whole_room(make_session, brain):
    # Spoken to at the PC, the Pi beside it is quiet too while he's heard.
    pc, pi = make_session(), make_session()
    held = []
    _noting_holds(held, ("pc", pc), ("pi", pi))
    brain.room_sessions = lambda name: [pc, pi]
    pc.conversation = ScriptedConversation()

    def answer(feed, timeline, pre_roll=None, pressed=False):
        # The room changing part way through doesn't change what's let go of.
        brain.room_sessions = lambda name: [pc]
        return None

    pc._handle_interaction = answer
    pc._converse({"talked_over": False, "feed": AudioFeed()})
    assert held == [("hold", "pc"), ("hold", "pi"), ("release", "pc"), ("release", "pi")]


@pytest.mark.parametrize("ringing", [True, False])
def test_what_goes_off_holds_the_music_on_the_whole_room(make_session, brain, ringing):
    # A timer ringing on the Pi isn't lost under music playing on the PC beside it.
    pi, pc = make_session(), make_session()
    held = []
    for name, session in (("pi", pi), ("pc", pc)):
        session.music = SimpleNamespace(hold=lambda name=name: held.append(("hold", name)),
                                        release=lambda after=0.0, name=name: held.append(("release", name, after)))
    brain.room_sessions = lambda name: [pi, pc]

    def ring(*args):
        # The room changing part way through doesn't change what's let go of.
        brain.room_sessions = lambda name: [pi]
        return True

    pi._announce_in_turn = ring
    assert pi.announce("Your timer is done.", ringing=ringing) is True
    assert held == [("hold", "pi"), ("hold", "pc"), ("release", "pi", 5), ("release", "pc", 5)]

    # Alone in its room, only its own, as before.
    held.clear()
    pi.announce("Your timer is done.", ringing=ringing)
    assert held == [("hold", "pi"), ("release", "pi", 5)]


def test_a_room_which_cant_be_looked_up_still_has_the_wake_answered_and_let_go(make_session, brain):
    # Held and let go alone, rather than the session being left busy for good.
    pi = make_session()
    held = []
    _noting_holds(held, ("pi", pi))

    def unreadable(name):
        raise OSError("disk gone")

    brain.room_sessions = unreadable
    pi.conversation = ScriptedConversation()
    answered = []
    pi._handle_interaction = lambda feed, timeline, pre_roll=None, pressed=False: answered.append(feed)
    pi._converse({"talked_over": False, "feed": AudioFeed()})
    assert len(answered) == 1
    assert held == [("hold", "pi"), ("release", "pi")]
    assert pi._idle.is_set() and pi.activity == "idle"


def test_a_satellite_alone_holds_only_its_own(make_session, brain):
    pi, kitchen = make_session(), make_session()
    held = []
    _noting_holds(held, ("pi", pi), ("kitchen", kitchen))
    brain.room_sessions = lambda name: [pi]
    pi.conversation = ScriptedConversation()
    pi._handle_interaction = lambda feed, timeline, pre_roll=None, pressed=False: None
    pi._converse({"talked_over": False, "feed": AudioFeed()})
    assert held == [("hold", "pi"), ("release", "pi")]


# Moving the music to another satellite, and playing something there

class MovingPlayback:
    """One song 'playing' on a satellite, paused or not until it's stopped."""

    sample_rate = 48000

    def __init__(self, paused, volume=1.0):
        self.paused = paused
        self.volume = volume
        self.stopped = False
        self.position = 0
        self.duration = 200.0
        self._done = threading.Event()

    def wait(self, timeout=None):
        return self._done.wait(timeout)

    def stop(self):
        self.stopped = True
        self._done.set()


class MovingSpeaker:
    """A satellite's speaker, keeping each song it was asked to play."""

    sample_rate = 48000

    def __init__(self):
        self.started = []

    def play_stream(self, song, volume=1.0, kind="reply", paused=False, most_ahead=None):
        self.started.append(MovingPlayback(paused, volume))
        return self.started[-1]


def _with_navidrome(session):
    """Gives a session a real Navidrome player on a speaker of its own, returning the speaker."""
    speaker = MovingSpeaker()
    player = NavidromePlayer("http://navidrome.local:4533", "nova", "secret", speaker, session.volume)
    # The song itself stands in for its audio.
    player._decode = lambda song, start=0.0: song
    session.music_player = session.actions.music = player
    session.music = music.MusicHold(player)
    return speaker


def test_move_during_a_reply_waits_for_it_and_the_source_stays_quiet(brain, connect, make_session):
    # Talking to the Pi, with the PC in the same room - both held while he's heard.
    pi, pc = make_session(connect("bedroom")[0]), make_session(connect("pc")[0])
    pi_speaker, pc_speaker = _with_navidrome(pi), _with_navidrome(pc)
    sessions, spoken = {"bedroom": pi, "pc": pc}, {"bedroom": "the Pi", "pc": "the PC"}
    brain.room_sessions = lambda name: [pi, pc] if name == "bedroom" else [pc, pi]
    brain.connected_sessions = lambda: [pi, pc]
    brain.session_for = sessions.get
    brain.find_satellite = lambda said, here=None: ("pc", None)
    brain.spoken_name = spoken.get
    brain.move_music = MethodType(Brain.move_music, brain)
    # Nothing is on its way to a phone.
    brain.from_nova = SimpleNamespace(forget_what_waits=lambda: None)
    brain.phone_moves = SimpleNamespace(stop=lambda: None, giver=lambda to, everyone: None)

    songs = [{"id": str(number), "title": f"Song {number}", "artist": "Band"} for number in range(1, 4)]
    pi.music_player._start(songs)
    assert wait_for(lambda: pi_speaker.started and not pi_speaker.started[0].paused)
    pi.conversation = ScriptedConversation()
    moved, during = [], []

    def answer(feed, timeline, pre_roll=None, pressed=False):
        moved.append(pi.actions.execute(Action("move_music", {"to": "the PC"})))
        # The reply isn't over, so the PC has the song ready but is not playing it.
        during.append(wait_for(lambda: pc_speaker.started and pc_speaker.started[-1].paused))
        return None

    pi._handle_interaction = answer
    pi._converse({"talked_over": False, "feed": AudioFeed()})

    assert [(result.ok, result.say) for result in moved] == [(True, "Moved to the PC.")]
    assert during == [True]
    # Let go at the end of the conversation, the PC plays on from the first song, and the Pi has none.
    pi.music.wait(), pc.music.wait()
    assert wait_for(lambda: not pc_speaker.started[-1].paused)
    assert len(pc_speaker.started) == 1 and pc.music_player.is_playing()
    assert not pi.music_player.has_music() and not pi.music_player.is_playing()
    assert len(pi_speaker.started) == 1 and pi_speaker.started[0].stopped


@pytest.mark.parametrize("connected, said", [(True, music.PHONE_MUSIC), (False, music.OPEN_ON_PHONE)])
def test_playing_on_a_phone_which_cant_yet_or_isnt_there_says_so(brain, connect, make_session, connected, said):
    pi = make_session(connect("bedroom")[0])
    phone = make_session(connect("phone")[0])
    brain.rooms.seen("phone", True, "phone")
    brain.find_satellite = lambda said, here=None: ("phone", None)
    brain.session_for = {"bedroom": pi, **({"phone": phone} if connected else {})}.get
    assert pi.actions.elsewhere("my phone") == (None, said)


def test_elsewhere_gives_the_named_sessions_executor(brain, connect, make_session):
    pi, pc = make_session(connect("bedroom")[0]), make_session(connect("pc")[0])
    named = {"the Pi": "bedroom", "the PC": "pc", "the Mac": "mac"}
    brain.find_satellite = lambda said, here=None: (named[said], None) if said in named else (None, f"Which one: {said}?")
    brain.session_for = {"bedroom": pi, "pc": pc}.get
    brain.spoken_name = {"mac": "the Mac"}.get
    asked = []
    brain.move_music = lambda spoken_at, said: asked.append((spoken_at, said)) or {"success": True, "message": "Moved."}

    assert pi.actions.elsewhere("the PC") == (pc.actions, None)
    # Itself too, which the executor takes for "here".
    assert pi.actions.elsewhere("the Pi") == (pi.actions, None)
    # One which is away, or no one at all, as the brain says it.
    assert pi.actions.elsewhere("the Mac") == (None, "The Mac isn't connected.")
    assert pi.actions.elsewhere("the phone") == (None, "Which one: the phone?")
    # A move is asked of the brain from the satellite spoken to.
    assert pi.actions.mover("the PC") == {"success": True, "message": "Moved."}
    assert asked == [("bedroom", "the PC")]


def test_elsewhere_says_which_satellite_is_here(brain, connect, make_session):
    pc = make_session(connect("pc")[0])
    heard = []
    brain.find_satellite = lambda said, here=None: heard.append((said, here)) or ("pc", None)
    brain.session_for = {"pc": pc}.get
    # "On this PC" said at the PC is the PC's own name for itself, which only the session knows.
    assert pc.actions.elsewhere("this device") == (pc.actions, None)
    assert heard == [("this device", "pc")]


def test_a_sessions_actions_know_how_a_satellite_is_called_and_how_to_wait_for_its_music(brain, make_session):
    session = make_session()
    brain.spoken_name = {"bedroom": "the Pi", "pc": "the PC"}.get
    assert session.actions.spoken_name("pc") == "the PC"
    waited = []
    session.music = SimpleNamespace(wait=lambda: waited.append("waited"))
    session.actions.settled()
    assert waited == ["waited"]


@pytest.mark.parametrize("in_one_room", [True, False])
def test_playing_on_another_satellite_pauses_the_rooms_own_music_for_good_when_it_shares_the_room(
        brain, connect, make_session, in_one_room):
    # At the Pi, with Drake asked for on the PC: in the same room, the Pi's own song is paused, as "pause"
    # would, and stays so once the reply is over - and in another room it carries on, as it did.
    pi, pc = make_session(connect("bedroom")[0]), make_session(connect("pc")[0])
    pi_speaker, pc_speaker = _with_navidrome(pi), _with_navidrome(pc)
    sessions, spoken = {"bedroom": pi, "pc": pc}, {"bedroom": "the Pi", "pc": "the PC"}
    brain.room_sessions = lambda name: [pi, pc] if in_one_room else [pi]
    brain.session_for = sessions.get
    brain.find_satellite = lambda said, here=None: ("pc", None)
    brain.spoken_name = spoken.get
    songs = [{"id": str(number), "title": f"Song {number}", "artist": "Band"} for number in range(1, 4)]

    def play(query=None, search_type=None):
        pc.music_player._start(songs)
        return {"success": True, "message": f"Playing {query}"}

    pc.music_player.play = play
    pi.music_player._start(songs)
    assert wait_for(lambda: pi_speaker.started and not pi_speaker.started[0].paused)
    pi.conversation = ScriptedConversation()
    played = []

    def answer(feed, timeline, pre_roll=None, pressed=False):
        # As the conversation does before it runs what was asked for.
        pi.music.wait()
        played.append(pi.actions.execute(Action("play_music", {"query": "Drake", "on": "the PC"})))
        return None

    pi._handle_interaction = answer
    pi._converse({"talked_over": False, "feed": AudioFeed()})

    assert [(result.ok, result.say) for result in played] == [(True, "Playing Drake on the PC.")]
    pi.music.wait(), pc.music.wait()
    assert wait_for(lambda: pc_speaker.started and not pc_speaker.started[-1].paused)
    if in_one_room:
        # Still queued, so it can be carried on, but paused for good.
        assert pi.music_player.has_music() and not pi.music_player.is_playing()
        assert pi_speaker.started[0].paused and not pi_speaker.started[0].stopped
    else:
        assert wait_for(lambda: pi.music_player.is_playing() and not pi_speaker.started[0].paused)
    assert len(pi_speaker.started) == 1


# Notes saved at a computer

def _brain_choosing_notes(brain, sessions, saving=("pc",)):
    """
    Has the brain here choose the computer a note is saved on, and name it, as the real Brain does,
    over a Pi ("bedroom", the default) and a PC ("pc") - the PC saying it saves notes unless saving says otherwise.

    Args:
        sessions: The sessions connected, by satellite name - what Brain.session_for finds.
        saving: The satellites which say they save notes.
    """
    brain.rooms.seen("bedroom", False, "pi", "bedroom" in saving)
    brain.rooms.seen("pc", True, "pc", "pc" in saving)
    brain.satellites = lambda: ["bedroom", "pc"]
    brain.session_for = sessions.get
    for method in ("_named_satellites", "find_satellite", "spoken_name", "not_connected", "notes_for",
                   "notes_saved_on"):
        setattr(brain, method, MethodType(getattr(Brain, method), brain))


def _noting(satellite, answers=None):
    """Has a satellite answer each note it's asked to save from answers, else as Bins.txt, and returns what it was asked."""
    asked = []

    def save_note(title, text, wait=5.0):
        asked.append((title, text))
        return answers.pop(0) if answers else {"file": "Bins.txt"}

    satellite.save_note = save_note
    return asked


def _at_the_pc(brain, connect, make_session, answers=None, saves_notes=True):
    """
    A session for the PC, which says it saves notes unless told it doesn't, with the notes
    its satellite was asked to save - each a title and text - which it answers from answers.

    Returns:
        The session, and the notes the satellite was asked to save.
    """
    satellite, _ = connect("pc")
    satellite.saves_notes = saves_notes
    asked = _noting(satellite, answers)
    session = make_session(satellite)
    _brain_choosing_notes(brain, {"pc": session}, saving=("pc",) if saves_notes else ())
    return session, asked


def _at_the_pi(brain, connect, make_session, answers=None, pc_connected=True, saving=("pc",)):
    """
    A session for the Pi, which saves no notes, and one for the PC, which is called Nathaniel's PC on the settings page.

    Returns:
        The Pi's session, the PC's session, the notes the PC was asked to save and those the Pi was.
    """
    pi_satellite, pc_satellite = connect("bedroom")[0], connect("pc")[0]
    pc_satellite.saves_notes = "pc" in saving
    pc_asked, pi_asked = _noting(pc_satellite, answers), _noting(pi_satellite)
    pi, pc = make_session(pi_satellite), make_session(pc_satellite)
    _brain_choosing_notes(brain, {"bedroom": pi, **({"pc": pc} if pc_connected else {})}, saving=saving)
    brain.rooms.set_called("pc", ["Nathaniel's PC"])
    return pi, pc, pc_asked, pi_asked


def _note(session, title="Bins", text="Green on Tuesday.", **params):
    return session.actions.execute(Action("save_note", {"title": title, "text": text, **params}, from_model=True))


def test_save_note_reply_names_the_file_without_extension(brain, connect, make_session):
    session, asked = _at_the_pc(brain, connect, make_session, [{"file": "Bins.txt"}, {"file": "Bins (2).txt"},
                                                                {"file": "Bins.txt.txt"}, {"file": "Notes"}])
    assert "save_note" in {tool["name"] for tool in session.actions.tool_schemas()}
    result = _note(session)
    assert (result.ok, result.say, result.confirm) == (True, "Saved to your Downloads as Bins.", "speak")
    assert asked == [("Bins", "Green on Tuesday.")]
    # Only a final ".txt" goes: the " (2)" is part of the name.
    assert _note(session).say == "Saved to your Downloads as Bins (2)."
    assert _note(session).say == "Saved to your Downloads as Bins.txt."
    assert _note(session).say == "Saved to your Downloads as Notes."


def test_save_note_error_is_said(brain, connect, make_session):
    session, _ = _at_the_pc(brain, connect, make_session,
                            [{"error": "There's no Downloads folder to save it in."}])
    result = _note(session)
    assert (result.ok, result.say) == (
        False, "I couldn't save it on the PC: There's no Downloads folder to save it in.")


def test_save_note_no_answer(brain, connect, make_session):
    # None is no answer in time, or the satellite going.
    session, asked = _at_the_pc(brain, connect, make_session, [None])
    result = _note(session)
    assert (result.ok, result.say) == (False, "The PC didn't answer, so the note wasn't saved.")
    assert asked == [("Bins", "Green on Tuesday.")]


def test_a_note_too_long_is_refused_before_anything_is_sent(brain, connect, make_session):
    session, asked = _at_the_pc(brain, connect, make_session)
    result = _note(session, text="x" * (notes.MOST_TEXT + 1))
    assert (result.ok, result.say) == (False, "I couldn't save it on the PC: That note's too long to save.")
    assert asked == []
    # The most there is, is sent.
    assert _note(session, text="x" * notes.MOST_TEXT).ok and len(asked) == 1


def test_a_note_which_cant_be_looked_up_by_name_is_still_saved(brain, connect, make_session):
    # The name is only wanted to say it couldn't, so a note saved here isn't reported lost over it.
    session, asked = _at_the_pc(brain, connect, make_session)

    def broken(name):
        raise OSError("the satellites can't be read")

    brain.spoken_name = broken
    result = _note(session)
    assert (result.ok, result.say) == (True, "Saved to your Downloads as Bins.")
    assert len(asked) == 1


def test_a_note_is_saved_through_the_satellite_and_its_text_is_never_logged(brain, connect, make_session, caplog):
    satellite, pi = connect("pc")
    satellite.saves_notes = True
    session = make_session(satellite)
    _brain_choosing_notes(brain, {"pc": session})
    done = []
    caplog.set_level(logging.DEBUG)
    thread = threading.Thread(target=lambda: done.append(_note(session, "Bins", "Green on Tuesday, secret.")))
    thread.start()
    assert wait_for(lambda: pi.messages("save_note"))
    # As the PC's satellite answers, with the file as it was made.
    pi.say("note_saved", id=pi.messages("save_note")[0]["id"], file="Bins (2).txt")
    thread.join(5)

    assert [(result.ok, result.say) for result in done] == [(True, "Saved to your Downloads as Bins (2).")]
    sent = [(message, payload) for message, payload in pi.received if message["type"] == "save_note"]
    assert [(message["title"], payload) for message, payload in sent] == [("Bins", b"Green on Tuesday, secret.")]
    # Never what it says; and its title, made from it, only along with what's said, as the
    # switch for transcripts in the log keeps or leaves out.
    assert "secret" not in caplog.text
    [saved] = [record for record in caplog.records if "Bins (2).txt" in record.getMessage()]
    assert getattr(saved, "transcript", False)


def test_a_note_at_the_pi_is_offered_while_a_computer_saves_notes(brain, connect, make_session):
    pi, pc, _, _ = _at_the_pi(brain, connect, make_session)
    assert pi.satellite.saves_notes is False
    assert "save_note" in {tool["name"] for tool in pi.actions.tool_schemas()}
    # Nor does it depend on the PC being connected: it's the one which saves them, asleep or not.
    asleep, _, _, _ = _at_the_pi(brain, connect, make_session, pc_connected=False)
    assert "save_note" in {tool["name"] for tool in asleep.actions.tool_schemas()}


def test_a_note_is_not_offered_when_no_satellite_saves_notes(brain, connect, make_session):
    pi, pc, _, _ = _at_the_pi(brain, connect, make_session, saving=())
    for session in (pi, pc):
        assert "save_note" not in {tool["name"] for tool in session.actions.tool_schemas()}
    # Asked for by name anyway, it's said rather than sent anywhere.
    result = _note(pi)
    assert (result.ok, result.say) == (False, "None of your computers can save notes.")


def test_a_note_named_for_the_pc_at_the_pi_is_saved_on_the_pc(brain, connect, make_session):
    pi, pc, pc_asked, pi_asked = _at_the_pi(brain, connect, make_session, [{"file": "Swimming.txt"}])
    result = _note(pi, "Swimming", "I'm going swimming.", where="my PC")
    assert (result.ok, result.say, result.confirm) == (
        True, "Saved to the Downloads on Nathaniel's PC as Swimming.", "speak")
    assert pc_asked == [("Swimming", "I'm going swimming.")] and pi_asked == []


def test_a_note_without_a_computer_named_at_the_pi_goes_to_the_one_which_saves_notes(brain, connect, make_session):
    pi, pc, pc_asked, pi_asked = _at_the_pi(brain, connect, make_session, [{"file": "Swimming.txt"}])
    # Said for the user to hear where it went, as it isn't where they are.
    result = _note(pi, "Swimming", "I'm going swimming.")
    assert (result.ok, result.say) == (True, "Saved to the Downloads on Nathaniel's PC as Swimming.")
    assert pc_asked == [("Swimming", "I'm going swimming.")] and pi_asked == []


def test_a_note_at_the_pc_is_said_to_be_saved_there_named_or_not(brain, connect, make_session):
    # With or without the PC named, at the PC itself it's saved there, as the user at it hears.
    pc, asked = _at_the_pc(brain, connect, make_session)
    assert _note(pc).say == "Saved to your Downloads as Bins."
    assert _note(pc, where="this PC").say == "Saved to your Downloads as Bins."
    assert _note(pc, where="").say == "Saved to your Downloads as Bins."
    # A model which gives something which isn't words is taken as none.
    assert _note(pc, where=5).say == "Saved to your Downloads as Bins."
    assert len(asked) == 4


def test_a_note_named_for_a_satellite_which_cant_save_notes_says_so(brain, connect, make_session):
    pi, pc, pc_asked, pi_asked = _at_the_pi(brain, connect, make_session)
    result = _note(pc, where="the Pi")
    assert (result.ok, result.say) == (False, "The Pi can't save notes.")
    assert pc_asked == [] and pi_asked == []


class FakeLists:
    """Stands in for Lists, saying what it was asked to add and, for each, what Lists says of the list it went on."""

    def __init__(self, reply=None):
        self.added = []
        self.reply = reply

    def add(self, items, said):
        self.added.append((items, said))
        if self.reply is not None:
            return self.reply
        return {"success": True, "message": f"Added {items[0]} to your notepad list."}


def _pc_asleep(brain, connect, make_session, lists=None, off=True):
    """
    The Pi's session with the PC not connected, and the lists to put notes on.

    Args:
        lists: The lists, or None for FakeLists.
        off: Whether Home Assistant says the PC is off ("Your PC's off.") - else only that Nova isn't running on it.

    Returns:
        The Pi's session, the lists, and the notes the PC was asked to save (none, while it's off).
    """
    pi, pc, pc_asked, _ = _at_the_pi(brain, connect, make_session, pc_connected=False)
    if off:
        brain.not_connected = lambda name: "Your PC's off."
    brain.lists = FakeLists() if lists is None else lists
    return pi, brain.lists, pc_asked


def test_a_note_for_a_pc_which_is_asleep_goes_on_the_notepad_list(brain, connect, make_session):
    pi, lists, pc_asked = _pc_asleep(brain, connect, make_session)
    # Named or not: the PC is the one which would have saved it.
    for params in ({"where": "my PC"}, {}):
        result = _note(pi, "Swimming", "I'm going swimming.", **params)
        assert (result.ok, result.say, result.confirm) == (
            True, "Your PC's off, so I've put it on your notepad list instead.", "speak")
    # The list Nova means by "notes", as manage_list adds to it.
    assert lists.added == [(["I'm going swimming."], "notes")] * 2
    assert pc_asked == []


def test_a_note_for_a_pc_with_no_nova_running_goes_on_the_list_too(brain, connect, make_session):
    pi, lists, _ = _pc_asleep(brain, connect, make_session, off=False)
    result = _note(pi, "Swimming", "I'm going swimming.", where="my PC")
    assert (result.ok, result.say) == (
        True, "Nova isn't running on Nathaniel's PC, so I've put it on your notepad list instead.")
    assert lists.added == [(["I'm going swimming."], "notes")]


def test_a_note_put_on_the_list_says_the_name_the_list_has(brain, connect, make_session, tmp_path):
    # As the real Lists words it, for a list Home Assistant calls "Notes".
    class FakeHome:
        added = []

        def todo_lists(self):
            return [{"id": "todo.notes", "name": "Notes", "count": 0, "aliases": []}]

        def add_item(self, list_id, item):
            self.added.append((list_id, item))

    home = FakeHome()
    lists = Lists(home, ChoiceStore(str(tmp_path / "lists.json"), {"main": None}))
    pi, _, _ = _pc_asleep(brain, connect, make_session, lists=lists)
    # The note's own "to your" isn't taken for where the list's name starts.
    result = _note(pi, "Gift", "Send it to your mum.", where="my PC")
    assert (result.ok, result.say) == (True, "Your PC's off, so I've put it on your notes list instead.")
    assert home.added == [("todo.notes", "Send it to your mum.")]


def test_a_note_put_on_the_list_is_one_line(brain, connect, make_session):
    pi, lists, _ = _pc_asleep(brain, connect, make_session)
    assert _note(pi, "Shopping", "  Milk\r\n eggs \n\n\nbread\n").ok
    assert lists.added == [(["Milk eggs bread"], "notes")]


def test_a_note_put_on_the_list_is_added_up_to_255_characters(brain, connect, make_session):
    pi, lists, _ = _pc_asleep(brain, connect, make_session)
    assert _note(pi, text="x" * 255).ok
    assert lists.added == [(["x" * 255], "notes")]
    # Counted as it goes on the list, not as it was said: a last newline is no more.
    assert _note(pi, text="x" * 255 + "\n").ok
    assert lists.added[-1] == (["x" * 255], "notes")
    result = _note(pi, text="x" * 256)
    assert (result.ok, result.say) == (
        False, "Your PC's off, and that note's too long for your notes list, so it wasn't saved.")
    assert len(lists.added) == 2


def test_a_note_which_the_list_wont_take_says_so(brain, connect, make_session):
    for reply in ({"success": False, "message": "I couldn't add that to your notepad list."},
                  {"success": False, "message": "You don't have a list called that."}):
        pi, lists, _ = _pc_asleep(brain, connect, make_session, lists=FakeLists(reply))
        result = _note(pi, where="my PC")
        assert (result.ok, result.say) == (False, "Your PC's off, and I couldn't put it on your notes list either.")
        assert len(lists.added) == 1
    # With no Home Assistant there are no lists at all.
    pi, lists, _ = _pc_asleep(brain, connect, make_session)
    brain.lists = None
    result = _note(pi, where="my PC")
    assert (result.ok, result.say) == (False, "Your PC's off, and I couldn't put it on your notes list either.")


def test_a_note_which_the_list_was_slow_to_take_says_nova_is_unsure(brain, connect, make_session):
    # Home Assistant may well have added it, so it isn't said to have failed.
    reply = {"success": False, "unsure": True, "message": "Home Assistant didn't answer in time, so I can't tell ... Have a look."}
    pi, lists, _ = _pc_asleep(brain, connect, make_session, lists=FakeLists(reply))
    result = _note(pi, where="my PC")
    assert (result.ok, result.say) == (
        False, "Your PC's off, and Home Assistant didn't answer in time, so I can't tell whether it went on your notes "
               "list. Have a look.")
    assert len(lists.added) == 1


def test_a_note_put_on_the_list_never_logs_its_text(brain, connect, make_session, caplog):
    pi, lists, _ = _pc_asleep(brain, connect, make_session)
    caplog.set_level(logging.DEBUG)
    assert _note(pi, "Bins", "Green on Tuesday, secret.", where="my PC").ok
    assert "secret" not in caplog.text


def test_a_note_is_not_put_on_the_list_for_any_other_reason(brain, connect, make_session):
    # Where it could still be, or wasn't asked for, or can't be helped: said as it was before.
    pi, pc, pc_asked, pi_asked = _at_the_pi(brain, connect, make_session, [None, {"error": "The folder's full."}])
    brain.lists = lists = FakeLists()
    # The PC didn't answer in time, so the file may yet land.
    assert _note(pi, where="my PC").say == "Nathaniel's PC didn't answer, so the note wasn't saved."
    # The PC answered with an error.
    assert _note(pi, where="my PC").say == "I couldn't save it on Nathaniel's PC: The folder's full."
    # The text is over what a note may be, which the brain refuses before it is sent.
    assert _note(pi, text="x" * (notes.MOST_TEXT + 1)).say == (
        "I couldn't save it on Nathaniel's PC: That note's too long to save.")
    # A satellite which can't save notes was named.
    assert _note(pc, where="the Pi").say == "The Pi can't save notes."
    assert lists.added == []
    # Two computers could have saved it: which one is asked.
    brain.rooms.seen("mac", True, "mac", True)
    brain.satellites = lambda: ["bedroom", "pc", "mac"]
    assert _note(pi).say == "Which one: Nathaniel's PC or the Mac?"
    assert lists.added == []


def test_a_note_at_a_computer_which_is_connected_is_not_put_on_the_list(brain, connect, make_session):
    pi, pc, pc_asked, _ = _at_the_pi(brain, connect, make_session)
    brain.lists = lists = FakeLists()
    assert _note(pi, where="my PC").say == "Saved to the Downloads on Nathaniel's PC as Bins."
    assert _note(pc).say == "Saved to your Downloads as Bins."
    assert lists.added == [] and len(pc_asked) == 2


def test_a_note_which_goes_wrong_on_another_satellite_names_it(brain, connect, make_session):
    pi, pc, pc_asked, _ = _at_the_pi(brain, connect, make_session, [None, {"error": "The folder's full."}])
    result = _note(pi, where="my PC")
    assert (result.ok, result.say) == (False, "Nathaniel's PC didn't answer, so the note wasn't saved.")
    result = _note(pi, where="my PC")
    assert (result.ok, result.say) == (False, "I couldn't save it on Nathaniel's PC: The folder's full.")
    assert len(pc_asked) == 2


def test_a_note_too_long_for_another_satellite_is_refused_before_anything_is_sent(brain, connect, make_session):
    pi, pc, pc_asked, _ = _at_the_pi(brain, connect, make_session)
    result = _note(pi, text="x" * (notes.MOST_TEXT + 1), where="my PC")
    assert (result.ok, result.say) == (
        False, "I couldn't save it on Nathaniel's PC: That note's too long to save.")
    assert pc_asked == []


def test_a_note_saved_on_another_satellite_never_logs_its_text(brain, connect, make_session, caplog):
    pi, pc, _, _ = _at_the_pi(brain, connect, make_session)
    caplog.set_level(logging.DEBUG)
    assert _note(pi, "Bins", "Green on Tuesday, secret.", where="my PC").ok
    assert "secret" not in caplog.text
    # What's logged says where it went.
    assert "Bins.txt" in caplog.text and "pc satellite" in caplog.text


def test_every_session_can_open_things_on_a_computer(brain, connect, make_session):
    session = make_session()
    computer = session.actions.computer
    assert isinstance(computer, ComputerControl) and computer.brain is brain and computer.satellite == "bedroom"
    # Offered once a computer which opens things has been seen, wherever the user is.
    assert "open_on_computer" not in {tool["name"] for tool in session.actions.tool_schemas()}
    brain.computers.set_apps("pc", [])
    assert "open_on_computer" in {tool["name"] for tool in session.actions.tool_schemas()}


def test_the_pi_is_offered_notes_but_saves_none_itself(brain, connect, make_session):
    # A satellite which doesn't say it saves notes - the Pi, or one from before there were any - is never
    # asked to save one: its notes go to a computer which does.
    pi, pc, pc_asked, pi_asked = _at_the_pi(brain, connect, make_session)
    assert pi.actions.notes is not None
    assert _note(pi).ok and _note(pi, where="my PC").ok
    assert pi_asked == [] and len(pc_asked) == 2
    # And with no computer which does, it's said, not sent.
    alone, _ = _at_the_pc(brain, connect, make_session, saves_notes=False)
    assert "save_note" not in {tool["name"] for tool in alone.actions.tool_schemas()}
    result = _note(alone)
    assert (result.ok, result.say) == (False, "None of your computers can save notes.")


def test_add_to_my_notes_is_still_the_list_at_the_pc(brain, connect, make_session):
    session, asked = _at_the_pc(brain, connect, make_session)
    # As it is once Home Assistant is set up: the lists are its.
    session.intents.home = object()
    for said in ("Add milk to my notes.", "Add milk to notes.", "Put milk on my notes list."):
        result = session.intents.match(said)
        assert [action.tool for action in result["actions"]] == ["add_to_list"], said
        assert result["actions"][0].params["item"] == "milk"
    assert asked == []


def test_closing_lets_go_of_the_device_the_music_and_the_satellites_sounds_once_in_order(make_session):
    class Recorder:
        def __init__(self, name, closed):
            self.name, self.closed = name, closed

        def stop(self):
            self.closed.append(self.name)

        def close(self):
            self.closed.append(self.name)

    session = make_session()
    closed = []
    session.device = Recorder("device", closed)
    session.music_player = Recorder("music", closed)
    session.speaker = Recorder("speaker", closed)

    session.close()
    session.close()
    assert closed == ["device", "music", "speaker"]


# Each satellite's own

def test_the_session_sends_its_satellite_the_longest_request(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    session.send_state()
    assert wait_for(lambda: pi.messages("state"))
    assert pi.messages("state")[-1]["longest_request"] == 15.0

    # Read as it is sent, so a save reaches it with no restart.
    brain.config.apply({("thresholds", "recording_timeout"): 22.0})
    session.send_state()
    assert wait_for(lambda: len(pi.messages("state")) == 2)
    assert pi.messages("state")[-1]["longest_request"] == 22.0


def test_what_the_actions_note_for_claude_goes_with_the_next_turn_here(brain, connect, make_session):
    # How an approval asked for here ended, which is said in a gap and isn't otherwise in Claude's history.
    session = make_session(connect()[0])
    session.actions.noted("The user refused \"Remove 'Dentist'\", so it was not done.")
    session.llm.remember("okay", "Okay.")
    assert session.llm.history[-1]["notes"] == ["The user refused \"Remove 'Dentist'\", so it was not done."]


def test_a_push_to_talk_satellite_is_sent_its_screen_orb(brain, connect, make_session):
    pc, pc_link = connect("pc", "pc.local")
    pc.push_to_talk = True
    session = make_session(pc)
    session.send_state()
    assert wait_for(lambda: pc_link.messages("state"))
    assert pc_link.messages("state")[-1]["screen_orb"] == {"on": True, "place": "bottom centre", "size": "medium"}

    # Read as it is sent, so a save reaches the PC with no restart.
    brain.config.apply({("computer", "screen_orb_size"): "large"})
    session.send_state()
    assert wait_for(lambda: len(pc_link.messages("state")) == 2)
    assert pc_link.messages("state")[-1]["screen_orb"] == {"on": True, "place": "bottom centre", "size": "large"}

    # Only a PC with a press to listen for has an orb to show.
    bedroom, bedroom_pi = connect()
    make_session(bedroom).send_state()
    assert wait_for(lambda: bedroom_pi.messages("state"))
    assert "screen_orb" not in bedroom_pi.messages("state")[-1]


@pytest.mark.parametrize("written, sent", [
    # config.yaml takes a choice in any case, but the satellite takes only the page's own
    # words - and refuses the whole setting, its "on" with it, for one it doesn't know.
    ({"screen_orb_place": "Top Left"}, {"on": True, "place": "top left", "size": "medium"}),
    ({"screen_orb": False, "screen_orb_place": " Top Left "}, {"on": False, "place": "top left", "size": "medium"}),
    ({"screen_orb_size": "enormous"}, {"on": True, "place": "bottom centre", "size": "medium"}),
    # Left empty by hand, which is no answer, rather than off.
    ({"screen_orb": None}, {"on": True, "place": "bottom centre", "size": "medium"}),
])
def test_a_screen_orb_written_by_hand_is_sent_as_the_satellite_takes_it(brain, connect, make_session, written, sent):
    pc, pc_link = connect("pc", "pc.local")
    pc.push_to_talk = True
    session = make_session(pc)
    brain.config.apply({("computer", name): value for name, value in written.items()})
    session.send_state()
    assert wait_for(lambda: pc_link.messages("state"))
    assert pc_link.messages("state")[-1]["screen_orb"] == sent


def test_a_push_to_talk_satellite_is_sent_its_app(brain, connect, make_session):
    pc, pc_link = connect("pc", "pc.local")
    pc.push_to_talk = True
    session = make_session(pc)
    brain.config.apply({("wrapped", "link"): "https://nova.example", ("computer", "mic_mute_minutes"): 45})
    session.send_state()
    assert wait_for(lambda: pc_link.messages("state"))
    # The shortcut is the default until he saves another.
    # Home is the brain's own network until he sets one.
    assert pc_link.messages("state")[-1]["app"] == {"shortcut": "ctrl+alt+n", "page": "https://nova.example",
                                                    "mic_mute_minutes": 45, "home_network": "192.0.2.0/24",
                                                    "feishin": False}

    # Each read as it is sent, so a save reaches the PC with no restart.
    brain.rooms.set_shortcut("pc", "ctrl+shift+f5")
    session.send_state()
    assert wait_for(lambda: len(pc_link.messages("state")) == 2)
    assert pc_link.messages("state")[-1]["app"]["shortcut"] == "ctrl+shift+f5"
    # None at all is said as nothing, so the app can tell it from one it wasn't told.
    brain.rooms.set_shortcut("pc", "")
    brain.config.apply({("wrapped", "link"): ""})
    session.send_state()
    assert wait_for(lambda: len(pc_link.messages("state")) == 3)
    assert pc_link.messages("state")[-1]["app"] == {"shortcut": "", "page": "", "mic_mute_minutes": 45,
                                                    "home_network": "192.0.2.0/24", "feishin": False}


def test_a_computer_is_sent_the_address_the_brain_worked_out_for_the_page(brain, connect, make_session):
    # Not only the one set under Wrapped, which a stranger with no Wrapped never sets: with
    # nothing set, its Settings and a second open of the app did nothing.
    pc, pc_link = connect("pc", "pc.local")
    pc.push_to_talk = True
    session = make_session(pc)
    brain.page_address = lambda: "https://nova.tail1234.ts.net"
    session.send_state()
    assert wait_for(lambda: pc_link.messages("state"))
    assert pc_link.messages("state")[-1]["app"]["page"] == "https://nova.tail1234.ts.net"


@pytest.mark.parametrize("machine, player, setting, sent", [
    # Only the setting on a PC or a Mac, with Navidrome playing, is a yes.
    ("pc", "navidrome", "feishin", True),
    ("mac", "navidrome", "feishin", True),
    ("pc", "navidrome", "nova", False),
    ("pc", "spotify", "feishin", False),
    ("pi", "navidrome", "feishin", False),
    (None, "navidrome", "feishin", False),
])
def test_a_computers_state_always_says_whether_it_plays_music_in_feishin(
        brain, connect, make_session, machine, player, setting, sent):
    pc, pc_link = connect("pc", "pc.local")
    pc.push_to_talk = True
    brain.rooms.seen("pc", True, machine)
    brain.rooms.set_music_in("pc", setting)
    brain.config.apply({("music", "player"): player})
    session = make_session(pc)
    session.send_state()
    assert wait_for(lambda: pc_link.messages("state"))
    # Said true or false every time, as the app leaves what it has when the state has no app, so a "false"
    # left out could never stop a remote which is running.
    assert pc_link.messages("state")[-1]["app"]["feishin"] is sent


def test_a_change_of_music_in_reaches_the_computer_in_its_next_state(brain, connect, make_session):
    pc, pc_link = connect("pc", "pc.local")
    pc.push_to_talk = True
    brain.rooms.seen("pc", True, "pc")
    brain.config.apply({("music", "player"): "navidrome"})
    session = make_session(pc)
    session.send_state()
    brain.rooms.set_music_in("pc", "feishin")
    session.send_state()
    brain.rooms.set_music_in("pc", "nova")
    session.send_state()
    assert wait_for(lambda: len(pc_link.messages("state")) == 3)
    assert [each["app"]["feishin"] for each in pc_link.messages("state")] == [False, True, False]


class NovaPlayer:
    """Nova's own player as a swap sees it: noting what's done to it, and whether Feishin's player had the
    satellite's state as it was closed."""

    name = "Navidrome"
    needs_internet = False

    def __init__(self, satellite, happened):
        self.satellite = satellite
        self.happened = happened
        self.happened.append("nova made")

    def now_playing(self):
        return None

    def cover(self):
        return None

    def was_playing(self):
        return False

    def pause_for_speech(self):
        self.happened.append("nova paused")

    def resume_after_speech(self):
        self.happened.append("nova resumed")

    def cancel_resume(self):
        pass

    def take_over(self, state):
        self.happened.append("nova took over")

    def close(self):
        self.happened.append("nova closed" if self.satellite.on_feishin_state is None
                             else "nova closed with Feishin's player hooked in")


FEISHIN_PLAYING = {"song": {"id": "s1", "title": "Song", "artist": "Band", "album": "Album", "duration": 180.0},
                   "playing": True, "position": 12.0, "volume": 40, "shuffle": False, "repeat": "off",
                   "queue": ["s1", "s2"], "index": 0, "start": 0, "length": 2}


@pytest.fixture
def computer_music(brain, connect, make_session, monkeypatch):
    """
    Makes the session of a PC whose app drives Feishin, with Navidrome the player and "Play music in" as
    given: the real make_player, with Nova's own player a NovaPlayer noting what happens to it.
    """
    monkeypatch.setattr(session_module, "MEDIA_EVERY", 0.05)
    monkeypatch.setenv("NAVIDROME_PASSWORD", "secret")
    brain.config.apply({("music", "player"): "navidrome", ("navidrome", "url"): "http://navidrome.local:4533",
                        ("navidrome", "username"): "nova"})
    monkeypatch.setattr(session_module, "make_player", music.make_player)
    happened = []

    def make(music_in, media_controls=False, drives=True, push_to_talk=True):
        pc, pc_link = connect("pc", "pc.local", media_controls=media_controls)
        pc.push_to_talk, pc.machine, pc.feishin = push_to_talk, "pc", drives
        monkeypatch.setattr(NavidromePlayer, "from_config",
                            lambda config, password, speaker, volume: NovaPlayer(pc, happened))
        brain.rooms.seen("pc", push_to_talk, "pc")
        brain.rooms.set_music_in("pc", music_in)
        return make_session(pc), pc, pc_link, happened

    return make


def test_a_wake_word_computer_set_to_feishin_keeps_novas_player(brain, computer_music):
    # Only a push-to-talk computer has the app which drives Feishin, and only it is sent app.feishin: one which
    # listens for a wake word could never be told to, so it keeps Nova's own player rather than one that can't play.
    session, pc, pc_link, happened = computer_music("feishin", push_to_talk=False)
    assert isinstance(session.music_player, NovaPlayer)
    assert session_module.plays_in_feishin(brain, "pc") is False


def test_swap_to_feishin_stops_nova_music_first(brain, computer_music):
    session, pc, pc_link, happened = computer_music("nova")
    nova = session.music_player
    assert isinstance(nova, NovaPlayer)

    brain.rooms.set_music_in("pc", "feishin")
    session._swap_player()

    # Nova's own music stopped for good before Feishin's player took the satellite's state, so the two never
    # both sound.
    assert happened == ["nova made", "nova closed"]
    player = session.music_player
    assert isinstance(player, FeishinPlayer) and pc.on_feishin_state == player._heard
    # Every holder of the player has the new one.
    assert session.music.player is player and session.actions.music is player
    assert session._room_players() == [player]
    # Asked again with nothing changed, it's left as it is.
    session._swap_player()
    assert session.music_player is player and happened == ["nova made", "nova closed"]


def test_swap_to_nova_leaves_feishin_alone(brain, computer_music):
    session, pc, pc_link, happened = computer_music("feishin")
    feishin = session.music_player
    assert isinstance(feishin, FeishinPlayer) and happened == []
    pc_link.say("feishin_state", state=FEISHIN_PLAYING)
    assert wait_for(lambda: feishin.is_playing())

    brain.rooms.set_music_in("pc", "nova")
    session._swap_player()

    # Feishin is asked nothing - it plays on - and no longer heard; Nova's player starts empty.
    nova = session.music_player
    assert isinstance(nova, NovaPlayer) and happened == ["nova made"]
    assert pc.on_feishin_state is None
    assert session.music.player is nova and session.actions.music is nova
    time.sleep(0.1)
    assert pc_link.messages("feishin") == []


def test_feishin_paused_for_nova_talking_is_carried_on_as_it_is_swapped_out(brain, computer_music):
    session, pc, pc_link, happened = computer_music("feishin")
    pc_link.feishin_answer = {"ok": True}
    pc_link.say("feishin_state", state=FEISHIN_PLAYING)
    assert wait_for(lambda: session.music_player.is_playing())
    session.music.hold()
    session.music.wait()
    assert [message["action"] for message in pc_link.messages("feishin")] == ["pause"]

    brain.rooms.set_music_in("pc", "nova")
    session._swap_player()

    # Carried on before the swap is over, so it's sent while the satellite still drives Feishin - and
    # going to Nova leaves Feishin playing.
    assert [message["action"] for message in pc_link.messages("feishin")] == ["pause", "resume"]
    session.music.release()
    session.music.wait()
    assert happened == ["nova made", "nova paused", "nova resumed"]
    time.sleep(0.1)
    assert [message["action"] for message in pc_link.messages("feishin")] == ["pause", "resume"]


def test_a_computer_set_to_feishin_whose_app_cant_drive_it_still_never_plays_nova_music(brain, computer_music):
    # Its hello without the flag - the remote's login lost, say: Feishin's player, which says what's wrong,
    # and its state says Feishin, as the player and the state ask the same question.
    session, pc, pc_link, happened = computer_music("feishin", drives=False)
    assert isinstance(session.music_player, FeishinPlayer) and happened == []
    session.send_state()
    assert wait_for(lambda: pc_link.messages("state"))
    assert pc_link.messages("state")[-1]["app"]["feishin"] is True


def test_a_closed_session_swaps_nothing(brain, computer_music):
    session, pc, pc_link, happened = computer_music("nova")
    session.close()
    brain.rooms.set_music_in("pc", "feishin")
    session._swap_player()
    # No player made for a session which has gone, to be left running.
    assert happened == ["nova made", "nova closed"]
    assert pc.on_feishin_state is None


def test_no_now_playing_sent_for_feishin(brain, computer_music):
    session, pc, pc_link, happened = computer_music("feishin", media_controls=True)
    pc_link.say("feishin_state", state=FEISHIN_PLAYING)
    assert wait_for(lambda: session.music_player.is_playing())
    running(session)
    # Feishin's own media session shows its music and has the keys: Nova sends nothing, and a press which
    # arrives anyway reaches nothing.
    pc_link.say("media", action="pause")
    time.sleep(0.3)
    assert now_playing(pc_link) == []
    assert pc_link.messages("feishin") == []

    # Back to Nova, its player's music is shown again.
    brain.rooms.set_music_in("pc", "nova")
    session._swap_player()
    assert wait_for(lambda: now_playing(pc_link))
    assert now_playing(pc_link)[0][0]["state"] == "stopped"


def test_a_swap_ending_with_no_player_leaves_the_controls_answering(brain, computer_music, monkeypatch, caplog):
    # Swapped to Feishin with no player to be had (Navidrome's password gone, say): the media controls and Home
    # Assistant's controls, made with the first player, find none, rather than failing on it every time.
    session, pc, pc_link, happened = computer_music("nova", media_controls=True)
    controls = session._device_controls()
    running(session)
    monkeypatch.setattr(FeishinPlayer, "from_config", lambda config, password, satellite: None)
    brain.rooms.set_music_in("pc", "feishin")
    with caplog.at_level(logging.ERROR):
        session._swap_player()
        assert session.music_player is None
        pc_link.say("media", action="next")
        time.sleep(0.3)
        assert (controls.now_playing(), controls.cover(), controls.playlists()) == (None, None, [])
        controls.playback("play_pause")
        controls.playback("next")
    assert "media controls" not in caplog.text
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []


def test_a_wake_word_satellite_is_sent_no_app(brain, connect, make_session):
    bedroom, bedroom_pi = connect()
    make_session(bedroom).send_state()
    assert wait_for(lambda: bedroom_pi.messages("state"))
    assert "app" not in bedroom_pi.messages("state")[-1]


@pytest.mark.parametrize("written", [None, 0, -5, 2.5, True, "45", []])
def test_minutes_left_empty_in_the_settings_are_the_default(brain, connect, make_session, written):
    pc, pc_link = connect("pc", "pc.local")
    pc.push_to_talk = True
    session = make_session(pc)
    # What config.yaml would refuse, written by hand, or left empty.
    brain.config.apply({("computer", "mic_mute_minutes"): written})
    session.send_state()
    assert wait_for(lambda: pc_link.messages("state"))
    assert pc_link.messages("state")[-1]["app"]["mic_mute_minutes"] == 60


def test_a_new_session_does_not_inherit_a_taken_shortcut(connect, make_session):
    first, _ = connect("pc", "pc.local")
    session = make_session(first)
    assert session.shortcut_taken is False
    # What the satellite said - see RemoteSatellite - is what the session says, from the moment it does.
    first.shortcut_taken = True
    assert session.shortcut_taken is True
    # A reconnect is a new satellite, with a new session over it, which hasn't been told it again yet.
    again, _ = connect("pc", "pc.local")
    assert make_session(again).shortcut_taken is False


def test_mute_is_kept_per_satellite_and_sent_to_it(brain, connect, make_session):
    bedroom, bedroom_pi = connect("bedroom", "bedroom-pi")
    kitchen, kitchen_pi = connect("kitchen", "kitchen-pi")
    in_bedroom, in_kitchen = make_session(bedroom), make_session(kitchen)

    in_bedroom.set_muted(True)
    assert in_bedroom.muted and not in_kitchen.muted
    # Sent with the volumes, for the satellite to mute its wake word by.
    assert wait_for(lambda: bedroom_pi.messages("state"))
    assert bedroom_pi.messages("state")[-1]["muted"] is True
    assert bedroom_pi.messages("state")[-1]["volumes"] == {"general": 0.7, "alarm": 1.0, "music": 0.5}
    assert kitchen_pi.messages("state") == []

    # Home Assistant's switch is the satellite's own too.
    in_kitchen._device_controls().set_muted(True)
    assert in_kitchen.muted
    assert wait_for(lambda: kitchen_pi.messages("state") and kitchen_pi.messages("state")[-1]["muted"] is True)
    in_kitchen.set_muted(False)

    # Kept, so the bedroom is still muted when it connects again.
    again, _ = connect("bedroom", "bedroom-pi")
    assert make_session(again).muted
    assert not make_session(connect("kitchen", "kitchen-pi")[0]).muted


def test_volume_named_at_another_satellite_is_changed_and_beeped_there(brain, connect, make_session):
    pi, pc = make_session(connect("bedroom")[0]), make_session(connect("pc")[0])
    named = {"the PC": "pc", "the Mac": "mac"}
    asked_here = []

    def find_satellite(said, here=None):
        asked_here.append(here)
        if said == "this device":
            return here, None
        return (named[said], None) if said in named else (None, "Which one: the phone?")

    brain.find_satellite = find_satellite
    brain.session_for = {"bedroom": pi, "pc": pc}.get
    brain.not_connected = lambda name: "Your Mac's off."
    # Itself with none named; else the one named, or what to say.
    assert pi.actions.device(None) == (pi, None)
    assert pi.actions.device("the PC") == (pc, None)
    assert pi.actions.device("the Mac") == (None, "Your Mac's off.")
    assert pi.actions.device("the phone") == (None, "Which one: the phone?")
    # "This device" is the one spoken at, as the brain is told.
    assert pi.actions.device("this device") == (pi, None) and pc.actions.device("this device") == (pc, None)
    assert set(asked_here) == {"bedroom", "pc"}

    beeps = []
    pc.speaker = SimpleNamespace(play_file=lambda path, volume: beeps.append((Path(path).name, volume)),
                                 close=lambda: None)
    result = pi.actions.execute(Action("set_volume", {"level": 40, "where": "the PC"}))
    assert result.ok and result.say and result.confirm == "speak"
    assert pc.volume.percent("general") == 40 and pi.volume.percent("general") == 70
    assert beeps == [("volume_beep.wav", 0.4)]
    # A spoken mute is the music's, never the microphone's.
    pi.actions.execute(Action("set_volume", {"mute": True}))
    assert not pi.muted


# "Mute" means the microphone (20 Nov)

@pytest.fixture
def pi_and_pc(brain, connect, make_session):
    """
    The Pi ("bedroom", listening for its wake word) and the PC (push-to-talk), both connected, with the
    brain finding, naming and ringing on them as the real Brain does - the PC's room's always-on one
    being the Pi, the default.
    """
    pi, pc = make_session(connect("bedroom")[0]), make_session(connect("pc")[0])
    sessions = {"bedroom": pi, "pc": pc}
    _brain_choosing_notes(brain, sessions)
    brain.default_satellite = lambda: "bedroom"
    brain.ring_on = MethodType(Brain.ring_on, brain)
    brain.sessions = sessions
    brain.away = MethodType(Brain.away, brain)
    return SimpleNamespace(pi=pi, pc=pc, sessions=sessions)


# Where a timer set at a phone goes off (26 Dec)

@pytest.fixture
def pi_and_phone(brain, connect, make_session):
    """The Pi ("bedroom", listening for its wake word) and the phone, both connected and at home."""
    sessions = {}
    brain.rooms.seen("bedroom", False, "pi")
    brain.rooms.seen("phone", True, "phone")
    brain.satellites = lambda: ["bedroom", "phone"]
    brain.default_satellite = lambda: "bedroom"
    brain.sessions, brain.session_for = sessions, sessions.get
    for method in ("_named_satellites", "find_satellite", "spoken_name", "not_connected", "away", "ring_on",
                   "ring_choices", "ring_place"):
        setattr(brain, method, MethodType(getattr(Brain, method), brain))
    # Made last, as each is given the brain's own ways of finding a place.
    sessions["bedroom"] = make_session(connect("bedroom")[0])
    sessions["phone"] = make_session(connect("phone", push_to_talk=True)[0])
    return SimpleNamespace(pi=sessions["bedroom"], phone=sessions["phone"], clock=brain.clock)


def _rings_on(clock):
    return {name: len(clock.overview(satellite=name)["timers"]) for name in ("bedroom", "phone")}


def test_a_timer_set_at_a_phone_at_home_goes_off_where_the_answer_says(pi_and_phone):
    talk, clock = pi_and_phone.phone.conversation, pi_and_phone.clock
    asked = talk.handle("Set a timer for ten minutes.")
    assert asked.say == "Timer set for 10 minutes. Should it go off on the Pi or your phone?" and asked.listen_again
    # Until it's answered, and if it never is.
    assert _rings_on(clock) == {"bedroom": 0, "phone": 1}
    assert talk.handle("On the Pi.", follow_up=True).say == "Okay, on the Pi."
    assert _rings_on(clock) == {"bedroom": 1, "phone": 0}


def test_a_timer_set_at_a_phone_away_from_home_goes_off_there_unasked_or_where_it_was_told_to(pi_and_phone):
    phone, clock = pi_and_phone.phone, pi_and_phone.clock
    phone.satellite.away = True
    reply = phone.conversation.handle("Set a timer for ten minutes.")
    assert (reply.say, reply.listen_again) == ("Timer set for 10 minutes.", False)
    result = phone.actions.execute(Action("set_timer", {"duration_seconds": 1200, "where": "the Pi"}, from_model=True))
    assert (result.say, result.question) == ("Timer set for 20 minutes. It'll ring on the Pi.", "")
    assert _rings_on(clock) == {"bedroom": 1, "phone": 1}


@pytest.mark.parametrize("where, because", [("the Pi", "Nova isn't running on the Pi"),
                                            ("my phone", "Nova isn't running on your phone")])
def test_a_timer_is_never_said_to_go_off_on_a_satellite_which_isnt_running(brain, connect, make_session, where, because):
    # At a PC with the Pi unplugged: a timer goes to the Pi with no place said, and would never have rung.
    sessions = {}
    for name, held, machine in (("bedroom", False, "pi"), ("phone", True, "phone"), ("pc", True, "pc")):
        brain.rooms.seen(name, held, machine)
    brain.satellites = lambda: ["bedroom", "phone", "pc"]
    brain.default_satellite = lambda: "bedroom"
    brain.sessions, brain.session_for = sessions, sessions.get
    for method in ("_named_satellites", "find_satellite", "spoken_name", "not_connected", "away", "ring_on",
                   "ring_choices", "ring_place"):
        setattr(brain, method, MethodType(getattr(Brain, method), brain))
    pc = sessions["pc"] = make_session(connect("pc", push_to_talk=True)[0])
    result = pc.actions.execute(Action("set_timer", {"duration_seconds": 600, "where": where}, from_model=True))
    assert result.say == f"Timer set for 10 minutes. {because}, so it'll go off here."
    assert len(brain.clock.overview(satellite="pc")["timers"]) == 1
    # With no place said it goes where it always has.
    pc.actions.execute(Action("set_timer", {"duration_seconds": 1200}, from_model=True))
    assert len(brain.clock.overview(satellite="bedroom")["timers"]) == 1


def test_a_timer_told_to_go_off_elsewhere_isnt_the_local_rules(pi_and_phone):
    # They'd set it and leave the place out.
    assert pi_and_phone.phone.intents.match("Set a timer for ten minutes on the Pi.") is None


def test_a_timer_set_at_the_pi_is_asked_nothing_and_may_be_told_to_go_off_on_the_phone(pi_and_phone):
    pi, clock = pi_and_phone.pi, pi_and_phone.clock
    reply = pi.conversation.handle("Set a timer for ten minutes.")
    assert (reply.say, reply.listen_again) == ("Timer set for 10 minutes.", False)
    result = pi.actions.execute(Action("set_timer", {"duration_seconds": 1200, "where": "my phone"}, from_model=True))
    assert result.say == "Timer set for 20 minutes. It'll ring on your phone."
    assert _rings_on(clock) == {"bedroom": 1, "phone": 1}


def test_mute_at_the_pi_mutes_the_pi(pi_and_pc):
    pi, pc = pi_and_pc.pi, pi_and_pc.pc
    result = pi.actions.execute(Action("mute_microphone", {"muted": True}))
    # Said with a sound, not words: the message is only logged.
    assert (result.ok, result.say, result.confirm, result.sound) == (True, "Microphone muted.", "sound", "mic_off.wav")
    assert pi.muted and not pc.muted
    # The settings page's and Home Assistant's mute, so its switch shows it.
    assert pi._device_controls().muted()
    on = pi.actions.execute(Action("mute_microphone", {"muted": False}))
    assert (on.say, on.confirm, on.sound) == ("Microphone on.", "sound", "mic_on.wav")
    assert not pi.muted
    # Spoken words reach it the same way.
    pi.actions.execute(pi.intents.match("Stop listening.")["actions"][0])
    assert pi.muted


def test_mute_at_the_pc_mutes_the_rooms_always_on_pi(pi_and_pc, brain):
    pi, pc = pi_and_pc.pi, pi_and_pc.pc
    result = pc.actions.execute(Action("mute_microphone", {"muted": True}))
    assert (result.ok, result.say, result.confirm) == (True, "The Pi's microphone is muted.", "sound")
    assert result.sound == "mic_off.wav" and pi.muted and not pc.muted
    # Back on from the PC, by name.
    result = pc.actions.execute(Action("mute_microphone", {"muted": False, "where": "the Pi"}))
    assert (result.ok, result.say, result.confirm) == (True, "The Pi's microphone is on.", "sound")
    assert result.sound == "mic_on.wav" and not pi.muted
    # A name he gave it is said as he wrote it, capitalised to start the sentence.
    brain.rooms.set_called("bedroom", ["bedroom Pi"])
    assert pc.actions.execute(Action("mute_microphone", {"muted": True})).say == "Bedroom Pi's microphone is muted."
    assert pi.muted


def test_mute_the_pc_says_it_only_listens_on_the_key(pi_and_pc, brain):
    pi, pc = pi_and_pc.pi, pi_and_pc.pc
    for session in (pi, pc):
        result = session.actions.execute(Action("mute_microphone", {"muted": True, "where": "the PC"}))
        assert not result.ok
        assert result.say == "The PC only listens while you hold the key, so there's nothing to mute."
    assert not pi.muted and not pc.muted
    # And with no always-on satellite to stand in for it, the PC's own plain "mute" says the same.
    brain.default_satellite = lambda: "pc"
    result = pc.actions.execute(Action("mute_microphone", {"muted": True}))
    assert result.say == "The PC only listens while you hold the key, so there's nothing to mute."
    assert not pi.muted and not pc.muted


def test_muting_a_phone_says_it_only_listens_when_tapped(pi_and_pc, brain, connect, make_session):
    pi = pi_and_pc.pi
    phone = make_session(connect("phone", machine="phone", push_to_talk=True)[0])
    brain.rooms.seen("phone", True, "phone")
    brain.satellites = lambda: ["bedroom", "pc", "phone"]
    pi_and_pc.sessions["phone"] = phone
    for muted, word in ((True, "mute"), (False, "unmute")):
        result = pi.actions.execute(Action("mute_microphone", {"muted": muted, "where": "the phone"}))
        assert not result.ok
        assert result.say == f"Your phone only listens when you tap it, so there's nothing to {word}."
    assert not pi.muted and not phone.muted


def test_my_phone_is_no_computer_to_a_request(brain, connect, make_session):
    brain.rooms.seen("pc", True, "pc")
    brain.names_satellite = lambda said: said in ("my phone", "my pc")
    brain.names_computer = lambda said: said == "my pc"
    brain.computer_meant = lambda spoken_at, where: ("pc", None)
    pc = make_session(connect("pc", machine="pc", push_to_talk=True)[0])
    # A computer is where to look something up, and a phone is a part of what is looked up.
    for place, action in (("PC", {"words": "how to take a screenshot", "where": "my pc"}),
                          ("phone", {"words": "how to take a screenshot on my phone"})):
        found = pc.intents.match(f"Google how to take a screenshot on my {place}.")
        assert [each.params for each in found["actions"]] == [action], place


def test_a_phone_is_told_only_its_page_home_network_and_drive_and_has_no_orb(make_session, connect, brain):
    brain.rooms.seen("phone", True, "phone")
    phone = make_session(connect("phone", machine="phone", push_to_talk=True)[0])
    assert phone._screen_orb() is None
    assert set(phone._app()) == {"page", "home_network", "drive"}


def test_only_a_phone_is_told_the_newest_app_and_where_it_is(make_session, connect, brain):
    apk = "https://github.com/example/nova/releases/download/phone-2/nova-phone.apk"
    brain.updates.phone_app = lambda: {"newest": 2, "get": apk}
    brain.rooms.seen("phone", True, "phone")
    brain.rooms.seen("pc", True, "pc")
    phone = make_session(connect("phone", machine="phone", push_to_talk=True)[0])
    assert (phone._app()["newest"], phone._app()["get"]) == (2, apk)
    pc = make_session(connect("pc", machine="pc", push_to_talk=True)[0])
    assert not {"newest", "get"} & set(pc._app())


# A phone on a drive (27 Dec): a satellite which listens for its wake word, but in no room of the house

def _on_a_drive(brain, connect, how="car", **says):
    """A phone the brain has let in on a drive, and its far end."""
    said = {**says, **({"push_to_talk": True} if how == "walk" else {"wake_word": "Hey Nova"})}
    brain.rooms.seen("phone", how == "walk", "phone")
    return connect("phone", hostname="phone", machine="phone", drive=how, **said)


@pytest.fixture(params=["car", "walk"])
def on_a_drive(request, pi_and_phone, brain, connect, make_session):
    """As pi_and_phone, still on the home network, but with the phone just off on a drive."""
    pi_and_phone.phone = brain.sessions["phone"] = make_session(_on_a_drive(brain, connect, request.param)[0])
    return pi_and_phone


def test_a_wake_on_a_drive_is_answered_as_a_pis_is(brain, connect, make_session):
    satellite, far = _on_a_drive(brain, connect)
    brain.stt.texts = ["Hey Nova, what time is it?"]
    running(make_session(satellite))

    far.wake(said())
    assert wait_for(lambda: far.messages("allow"))
    kinds = [message["type"] for message, _ in far.received if message["type"] != "stream_audio"]
    # The listening sound is the brain's to play, as no press has already answered.
    assert kinds == ["silence", "play_sound", "stop_listening", "play_stream", "stream_end", "allow"]
    assert far.messages("play_sound")[0]["name"] == "listening.wav"
    assert len(brain.tts.said) == 1 and brain.tts.said[0].startswith("It's ")


def test_a_timer_set_on_a_drive_goes_to_the_phones_own_alarms_and_asks_nothing(on_a_drive):
    phone, clock = on_a_drive.phone, on_a_drive.clock
    reply = phone.conversation.handle("Set a timer for ten minutes.")
    assert (reply.say, reply.listen_again) == ("Timer set for 10 minutes.", False)
    assert _rings_on(clock) == {"bedroom": 0, "phone": 1}
    # Which is the copy the phone rings from by itself.
    assert [entry["kind"] for entry in clock.copy_for("phone")] == ["timer"] and clock.copy_for("bedroom") == []
    # And a "stop" there stops nothing in the house.
    assert phone.actions.stop_reaches() == ["phone"]


@pytest.mark.parametrize("where", [None, "my phone"])
def test_mute_the_microphone_on_a_drive_says_how_to_end_it(pi_and_phone, brain, connect, make_session, where):
    phone = brain.sessions["phone"] = make_session(_on_a_drive(brain, connect)[0])
    params = {"muted": True, **({"where": where} if where else {})}
    result = phone.actions.execute(Action("mute_microphone", params))
    assert (result.ok, result.say) == (False, "Say end hands-free, and I'll stop listening.")
    assert not phone.muted and not pi_and_phone.pi.muted


def test_a_phone_muted_before_a_drive_can_be_unmuted_on_it(pi_and_phone, brain, connect, make_session):
    # Muted, it hears no wake word in the car, so what turns that back on has to work: said at the Pi, say.
    phone = brain.sessions["phone"] = make_session(_on_a_drive(brain, connect)[0])
    phone.set_muted(True)
    result = pi_and_phone.pi.actions.execute(Action("mute_microphone", {"muted": False, "where": "my phone"}))
    assert (result.ok, result.say) == (True, "Your phone's microphone is on.")
    assert not phone.muted


def test_mute_the_microphone_on_a_walk_says_it_only_listens_when_tapped(pi_and_phone, brain, connect, make_session):
    phone = brain.sessions["phone"] = make_session(_on_a_drive(brain, connect, "walk")[0])
    result = phone.actions.execute(Action("mute_microphone", {"muted": True}))
    assert result.say == "Your phone only listens when you tap it, so there's nothing to mute."
    assert not pi_and_phone.pi.muted


@pytest.mark.parametrize("how", ["car", "walk"])
def test_nothing_of_the_houses_is_playing_where_a_phone_on_a_drive_is(brain, connect, make_session, how):
    # Home Assistant has it in the bedroom wherever it goes, and a film there had it need a surer wake word.
    phone = _in_room(make_session(_on_a_drive(brain, connect, how)[0]), "Bedroom", "devphone")
    pi = _in_room(make_session(connect("bedroom")[0]), "Bedroom", "devbedroom")
    brain.connected_sessions = lambda: [phone, pi]
    brain.media = _playing(("media_player.bedroom_tv", "Bedroom TV", "Bedroom", "devtv", None))
    assert phone.playing_here() == [] and pi.playing_here() == ["Bedroom TV"]


def test_on_a_drive_the_phone_has_its_own_bar_for_its_wake_word(brain, connect, make_session):
    brain.config.apply({("thresholds", "wake_word_confidence"): 0.7, ("phone", "wake_word_confidence"): 0.4})
    satellite, far = _on_a_drive(brain, connect)
    assert make_session(satellite).send_state()
    assert wait_for(lambda: far.messages("state"))
    state = far.messages("state")[-1]
    assert (state["wake_confidence"], state["usual_wake_confidence"]) == (0.4, 0.4)
    # Every other satellite's is as it was, a phone's which isn't on a drive too.
    satellite, far = connect("phone-2", machine="phone", push_to_talk=True)
    assert make_session(satellite).send_state()
    assert wait_for(lambda: far.messages("state"))
    assert far.messages("state")[-1]["wake_confidence"] == 0.7


@pytest.mark.parametrize("how", [None, "car", "walk"])
def test_a_phone_is_told_what_it_needs_for_a_drive_before_and_on_one(brain, connect, make_session, how):
    apk = "https://github.com/example/nova/releases/download/phone-6/nova-phone.apk"
    brain.updates.phone_app = lambda: {"newest": 6, "get": apk}
    brain.page_address = lambda: "https://nova.example"
    if how is None:
        brain.rooms.seen("phone", True, "phone")
        satellite, _ = connect("phone", machine="phone", push_to_talk=True)
    else:
        satellite, _ = _on_a_drive(brain, connect, how)
    phone = make_session(satellite)
    app = {"page": "https://nova.example", "home_network": "192.0.2.0/24", "newest": 6, "get": apk}
    assert phone._app() == {**app, "drive": {"car": "", "stop_minutes": 15, "walk_minutes": 60, "wake": None}}
    assert phone._screen_orb() is None

    brain.rooms.set_car("phone", "00112233445566aa")
    brain.config.apply({("phone", "stop_minutes"): 20, ("phone", "walk_minutes"): 90})
    listed = {"word": "Hey Nova", "files": []}
    brain.wake_files = SimpleNamespace(listed=lambda: listed)
    assert phone._app() == {**app, "drive": {"car": "00112233445566aa", "stop_minutes": 20, "walk_minutes": 90,
                                             "wake": listed}}


@pytest.mark.parametrize("written", [None, 0, -5, True, "ten", 2.5])
def test_minutes_of_a_drive_which_make_no_sense_are_the_default(brain, connect, make_session, written):
    brain.config.apply({("phone", "stop_minutes"): written, ("phone", "walk_minutes"): written})
    drive = make_session(_on_a_drive(brain, connect)[0])._app()["drive"]
    assert (drive["stop_minutes"], drive["walk_minutes"]) == (15, 60)


@pytest.fixture
def wake_model(brain, tmp_path):
    """All three of the files a phone listens with, made up, on the brain - and the folder they're in."""
    folder = tmp_path / "models"
    folder.mkdir()
    for name in ("melspectrogram.onnx", "embedding_model.onnx", "hey_nova.onnx"):
        (folder / name).write_bytes(name.encode())
    brain.wake_files = WakeFiles(str(folder), str(folder))
    return folder


def test_a_phone_is_given_the_wake_word_files_it_was_told_of(brain, connect, make_session, wake_model):
    satellite, far = _on_a_drive(brain, connect)
    assert make_session(satellite).send_state()
    far.say("wake_file", name="hey_nova.onnx", **{"from": 4})
    assert wait_for(lambda: far.messages("wake_file"))
    assert [(message["from"], payload) for message, payload in far.received if message["type"] == "wake_file"] == [
        (4, b"nova.onnx")]
    # One it was never told of is only gone, and nothing new comes of asking.
    far.say("wake_file", name="satellites.json", **{"from": 0})
    assert wait_for(lambda: len(far.messages("wake_file")) == 2)
    assert far.messages("wake_file")[1] == {"type": "wake_file", "name": "satellites.json", "problem": "gone"}
    assert len(far.messages("state")) == 1


def test_a_phone_part_way_through_a_file_which_changed_is_told_and_given_the_new_list(brain, connect, make_session,
                                                                                      wake_model):
    satellite, far = _on_a_drive(brain, connect)
    assert make_session(satellite).send_state()
    (wake_model / "hey_nova.onnx").write_bytes(b"another model altogether")
    # Told of the new one, but not this phone: the rest of it mustn't be added to the first half of the old.
    brain.wake_files.listed()
    far.say("wake_file", name="hey_nova.onnx", **{"from": 4})
    assert wait_for(lambda: len(far.messages("state")) == 2)
    assert far.messages("wake_file") == [{"type": "wake_file", "name": "hey_nova.onnx", "problem": "gone"}]
    kinds = [message["type"] for message, _ in far.received]
    assert kinds.index("wake_file") < len(kinds) - 1 - kinds[::-1].index("state")
    assert far.messages("state")[1]["app"]["drive"]["wake"]["files"][2]["size"] == 24
    far.say("wake_file", name="hey_nova.onnx", **{"from": 0})
    assert wait_for(lambda: len(far.messages("wake_file")) == 2)
    assert [payload for message, payload in far.received if message["type"] == "wake_file"][1] == \
        b"another model altogether"


def test_in_the_car_only_the_wake_word_cuts_in_whatever_the_car_calls_itself(brain, connect, make_session):
    # A car's Bluetooth says it is headphones, which nothing of Nova's voice comes back from, and it isn't.
    for how, cuts_in in (("car", False), ("walk", True)):
        satellite, _ = _on_a_drive(brain, connect, how)
        satellite.echo_ready = satellite.echo_unheard = True
        assert make_session(satellite)._voice_cuts_in_here() is cuts_in


@pytest.mark.parametrize("how, kind", [("car", "wake word"), ("walk", "tap to talk")])
def test_a_phone_on_a_drive_is_said_to_claude_as_it_listens(brain, connect, make_session, how, kind):
    phone = make_session(_on_a_drive(brain, connect, how)[0])
    brain.spoken_name = {"phone": "your phone"}.get
    assert phone._here() == f"You're speaking through the user's phone ({kind})."


@pytest.mark.parametrize("how", ["car", "walk"])
def test_a_recording_on_a_drive_ends_by_the_rules_a_phones_do(brain, connect, make_session, monkeypatch, how):
    # The radio is taken for speech for as long as it plays, as a game beside a computer is.
    asked = _recordings(monkeypatch)
    listener = QuietWordsTranscription("What time is it?")
    _record(make_session(_on_a_drive(brain, connect, how)[0]), brain, listener)
    (kwargs,) = asked
    assert kwargs["voice_drop"] == pytest.approx(0.126, abs=0.001)
    assert kwargs["words_quiet"] == listener.quiet_words


@pytest.mark.parametrize("how", ["car", "walk"])
def test_a_phone_on_a_drive_gets_no_playlist_tiles(brain, connect, make_session, how):
    assert make_session(_on_a_drive(brain, connect, how)[0])._device_controls().playlist_tiles is False


def _talking_on_a_drive(brain, connect, make_session, monkeypatch, *texts, how="car", reply="It sails at noon."):
    """
    Has "Let's talk." said to a phone on a drive, with the real conversation and a Claude which gives the same reply
    to all. Given what's heard after it, gives the session, its far end and what Claude was asked, each with whether
    it was told that it was heard in the car just after Nova spoke.
    """
    brain.open_conversation = OpenConversation(lambda: {"enabled": True, "idle_minutes": 5})
    satellite, far = _on_a_drive(brain, connect, how, conversations=True)
    session, asked = make_session(satellite), []
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: asked.append(
        (text, kwargs["unwoken"], kwargs.get("in_car", False))) or {"response": reply, "actions": [], "success": True})
    brain.stt.texts = ["Let's talk.", *texts]
    running(session)
    far.wake(said(), pressed=how == "walk")
    return session, far, asked


@pytest.mark.parametrize("reply", ["It sails at noon.", "Which ferry?"], ids=["a remark", "a question"])
def test_in_the_car_what_is_said_just_after_nova_spoke_is_put_to_claude_as_said_to_it(
        brain, connect, make_session, monkeypatch, reply):
    # On the first drive a real question was dropped as the room's talk, and then a "Hello?" as a lone word.
    session, far, asked = _talking_on_a_drive(brain, connect, make_session, monkeypatch, "Hello.",
                                              "Hang on, does that include the ferry?", reply=reply)
    far.answers = [said(before=0, after=2) for _ in range(2)]
    assert wait_for(lambda: len(asked) == 2, seconds=TURNS)
    assert asked == [("Hello.", True, True), ("Hang on, does that include the ferry?", True, True)]
    _ended(session)


@pytest.mark.parametrize("how, within", [("walk", 20), ("car", 0)], ids=["on a walk", "long after she spoke"])
def test_otherwise_a_drives_open_turns_are_judged_as_any(brain, connect, make_session, monkeypatch, how, within):
    monkeypatch.setattr(session_module, "JUST_SPOKE", within)
    session, far, asked = _talking_on_a_drive(brain, connect, make_session, monkeypatch, "Hello.",
                                              "Hang on, does that include the ferry?", how=how)
    far.answers = [said(before=0, after=2) for _ in range(2)]
    assert wait_for(lambda: len(asked) == 1 and len(far.messages("listen")) == 3, seconds=TURNS)
    assert asked == [("Hang on, does that include the ferry?", True, False)]
    _ended(session)


@pytest.mark.parametrize("reply, renews", [("It sails at noon.", True), ("Could you say that again?", False)])
def test_a_question_back_in_the_car_doesnt_open_another_twenty_seconds(brain, connect, make_session, monkeypatch,
                                                                       reply, renews):
    session, far, asked = _talking_on_a_drive(brain, connect, make_session, monkeypatch, "Does that include the ferry?",
                                              reply=reply)
    heard = _open_microphone(far, after=1)
    assert wait_for(lambda: far.messages("listen"), seconds=TURNS)
    before = session._spoke_at
    heard.put(said(before=0, after=2))
    assert wait_for(lambda: len(far.messages("listen")) == 2, seconds=TURNS)
    assert asked == [("Does that include the ferry?", True, True)]
    assert (session._spoke_at > before) is renews
    _ended(session)


def test_nonsense_in_the_car_isnt_answered_for_ever(brain, connect, make_session, monkeypatch):
    # A radio which isn't the phone's own: each "say that again?" used to have the next line taken as said to Nova.
    # The turns here take no time of their own, so the session's clock goes on by three seconds with each: a machine's
    # own speed then makes no difference to when the twenty are over.
    turned = [0]

    class Clock:
        def __getattr__(self, name):
            return getattr(time, name)

        def monotonic(self):
            return time.monotonic() + 3 * turned[0]

    monkeypatch.setattr(session_module, "time", Clock())
    session, far, asked = _talking_on_a_drive(brain, connect, make_session, monkeypatch, *["And back to the studio."] * 60)

    def process_query(text, **kwargs):
        asked.append(kwargs.get("in_car", False))
        turned[0] += 1
        return ({"response": "Could you say that again?", "actions": [], "success": True} if asked[-1]
                else {"response": "", "actions": [], "success": True, "not_for_me": True})

    monkeypatch.setattr(session.llm, "process_query", process_query)
    far.answers = [said(before=0, after=2) for _ in range(60)]
    assert wait_for(lambda: session._idle.is_set() and far.messages("allow"), seconds=2 * TURNS)
    # Asked again while it may have been him, and then let go of as anywhere.
    assert asked[0] is True and asked[-3:] == [False] * 3 and asked.count(True) <= session_module.JUST_SPOKE / 3 + 1
    assert brain.tts.said[-1] == "I'll leave it there."


@pytest.mark.parametrize("longest, long", [(1, 30), (90, 1)], ids=["cut off at the limit", "very long"])
def test_a_very_long_turn_in_the_car_isnt_put_as_said_to_nova(brain, connect, make_session, monkeypatch, longest, long):
    monkeypatch.setattr(session_module, "LONG_TURN", long)
    brain.config.data["conversation"] = {"longest_turn": longest}
    session, far, asked = _talking_on_a_drive(brain, connect, make_session, monkeypatch, "And back to the studio.")
    far.answers = [said(seconds=2, before=0, after=2)]
    assert wait_for(lambda: asked, seconds=TURNS)
    assert asked == [("And back to the studio.", True, False)]
    _ended(session)


def test_a_request_woken_in_the_car_is_never_put_as_an_open_turn(brain, connect, make_session, monkeypatch):
    session, far, asked = _talking_on_a_drive(brain, connect, make_session, monkeypatch, "Hello.", "And the ferry?")
    far.answers = [said(before=0, after=2)]
    # Her answer, which he says "Hey Nova" over.
    far.held = {2}
    assert wait_for(lambda: len(asked) == 1 and len(far.messages("play_stream")) == 2, seconds=TURNS)
    far.wake(said(), talked_over=True)
    assert wait_for(lambda: len(asked) == 2, seconds=TURNS)
    assert asked == [("Hello.", True, True), ("And the ferry?", False, False)]
    _ended(session)


def test_what_nova_says_by_itself_counts_as_her_last_words_too(brain, connect, make_session):
    satellite, _ = _on_a_drive(brain, connect)
    session = make_session(satellite)
    session.announce(None, sound="timer_beep.wav", ringing=True)
    assert session._spoke_at is None
    before = time.monotonic()
    session.announce("Your article: rain by four.")
    assert before < session._spoke_at <= time.monotonic()


def test_a_conversation_ended_as_not_for_nova_is_heard_to_end_in_the_car(brain, connect, make_session, monkeypatch):
    session, far, asked = _talking_on_a_drive(brain, connect, make_session, monkeypatch, *["Left at the lights."] * 3)
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: {
        "response": "", "actions": [], "success": True, "not_for_me": True})
    far.answers = [said(before=0, after=2) for _ in range(3)]
    assert wait_for(lambda: session._idle.is_set() and far.messages("allow"), seconds=TURNS)
    assert brain.tts.said == ["Go ahead.", "I'll leave it there."] and _sounds(far)[-1] == "not_heard.wav"


@pytest.mark.parametrize("sound", [np.zeros(16000, np.int16), said(before=0, after=0)], ids=["silence", "a cough"])
def test_a_press_on_a_walk_ends_a_conversation_in_which_he_says_nothing(brain, connect, make_session, monkeypatch, sound):
    # With the phone in his pocket the headphones' button is all he has to end it with.
    session, far, asked = _talking_on_a_drive(brain, connect, make_session, monkeypatch, "", how="walk")
    assert wait_for(lambda: far.messages("listen"), seconds=TURNS)
    far.send_audio(sound)
    far.say("audio_end", reason="pressed")
    assert wait_for(lambda: session._idle.is_set() and far.messages("allow"), seconds=TURNS)
    # As "that's all" ends it, with the falling sound and nothing more said.
    assert _sounds(far)[-1] == "not_heard.wav" and brain.tts.said == ["Go ahead."]
    assert [message["on"] for message in far.messages("conversation")] == [True, False]
    assert len(far.messages("listen")) == 1 and asked == []


def test_a_press_on_a_walk_after_his_words_has_them_answered_and_the_conversation_goes_on(
        brain, connect, make_session, monkeypatch):
    session, far, asked = _talking_on_a_drive(brain, connect, make_session, monkeypatch, "When does the ferry go?",
                                              how="walk")
    assert wait_for(lambda: far.messages("listen"), seconds=TURNS)
    far.send_audio(said(before=0, after=0))
    far.say("audio_end", reason="pressed")
    assert wait_for(lambda: len(far.messages("listen")) >= 2, seconds=TURNS)
    assert [text for text, *_ in asked] == ["When does the ferry go?"]
    assert brain.open_conversation.on_at("phone")
    _ended(session)


def test_a_press_on_a_walk_whose_words_couldnt_be_heard_is_apologised_for_and_ends_nothing(
        brain, connect, make_session, monkeypatch):
    # He did speak, so it isn't his way to end the conversation: speech-to-text failed.
    failed = FakeTranscription()
    failed.finish = lambda audio, **how: {"text": "", "error": "Failed to decode"}
    session, far, asked = _talking_on_a_drive(brain, connect, make_session, monkeypatch, failed, how="walk")
    assert wait_for(lambda: far.messages("listen"), seconds=TURNS)
    far.send_audio(said(before=0, after=0))
    far.say("audio_end", reason="pressed")
    assert wait_for(lambda: len(far.messages("listen")) >= 2, seconds=TURNS)
    assert brain.tts.said == ["Go ahead.", "Sorry, something went wrong there. Try again."] and asked == []
    assert brain.open_conversation.on_at("phone")
    _ended(session)


def test_a_tap_in_the_car_only_ends_the_turn(brain, connect, make_session, monkeypatch):
    session, far, _ = _talking_on_a_drive(brain, connect, make_session, monkeypatch)
    assert wait_for(lambda: far.messages("listen"), seconds=TURNS)
    far.send_audio(np.zeros(16000, np.int16))
    far.say("audio_end", reason="pressed")
    assert wait_for(lambda: len(far.messages("listen")) == 2, seconds=TURNS)
    assert brain.open_conversation.on_at("phone")
    _ended(session)


@pytest.fixture
def quick_music(monkeypatch):
    """Music counts as played again half a second into a conversation, and ends one in half a second."""
    for name, seconds in (("MUSIC_AGAIN_AFTER", 0.5), ("MUSIC_ENDS_AFTER", 0.5), ("MUSIC_TURN_MOST", 1.0)):
        monkeypatch.setattr(session_module, name, seconds)


def _another_app_plays(session, far, on=True):
    """The phone says that another app plays, or doesn't any more, and the brain has heard it."""
    far.say("playing", on=on)
    assert wait_for(lambda: (session.satellite.others_play_since is not None) is on)


def test_the_times_of_a_drives_music_are_as_agreed():
    assert (session_module.MUSIC_ENDS_AFTER, session_module.JUST_SPOKE) == (3.0, 20.0)
    assert (session_module.MUSIC_AGAIN_AFTER, session_module.LONG_TURN) == (10.0, 30.0)


@pytest.mark.parametrize("sings", [False, True], ids=["as it waits", "as it records the song"])
def test_music_played_in_a_conversation_ends_it_and_none_of_it_is_kept(brain, connect, make_session, monkeypatch,
                                                                       quick_music, sings):
    session, far, asked = _talking_on_a_drive(brain, connect, make_session, monkeypatch, "Oh my darling, oh my darling")
    loud = threading.Event()
    _open_microphone(far, after=1, talking=loud)
    assert wait_for(lambda: far.messages("listen"), seconds=TURNS)
    time.sleep(0.8)
    _another_app_plays(session, far)
    if sings:
        loud.set()
    assert wait_for(lambda: session._idle.is_set() and far.messages("allow"), seconds=TURNS)
    # As "that's all" ends it: with the falling sound, and nothing more said, as he has turned to his music.
    assert _sounds(far)[-1] == "not_heard.wav" and brain.tts.said == ["Go ahead."]
    assert [message["on"] for message in far.messages("conversation")] == [True, False]
    assert len(far.messages("listen")) == 1 and asked == []


def test_music_which_stops_again_leaves_the_conversation_on(brain, connect, make_session, monkeypatch, quick_music):
    session, far, asked = _talking_on_a_drive(brain, connect, make_session, monkeypatch)
    _open_microphone(far, after=1)
    assert wait_for(lambda: far.messages("listen"), seconds=TURNS)
    time.sleep(0.8)
    _another_app_plays(session, far)
    time.sleep(0.2)
    _another_app_plays(session, far, on=False)
    time.sleep(1)
    assert brain.open_conversation.on_at("phone")
    _ended(session)


def test_music_which_comes_back_by_itself_as_a_conversation_begins_doesnt_end_it(brain, connect, make_session,
                                                                                 monkeypatch, quick_music):
    monkeypatch.setattr(session_module, "MUSIC_AGAIN_AFTER", 2.0)
    session, far, asked = _talking_on_a_drive(brain, connect, make_session, monkeypatch)
    _open_microphone(far, after=1)
    assert wait_for(lambda: far.messages("listen"), seconds=TURNS)
    # Given the sound back after the request before, say: Nova pauses it a moment later, or it plays on regardless.
    _another_app_plays(session, far)
    time.sleep(3)
    assert brain.open_conversation.on_at("phone")
    # Paused and played again, it's his doing.
    _another_app_plays(session, far, on=False)
    _another_app_plays(session, far)
    assert wait_for(lambda: not brain.open_conversation.on_at("phone"), seconds=TURNS)


@pytest.mark.parametrize("words, first", [("What about the ferry", True), ("Hey Nova, what about the ferry", False)],
                         ids=["said before it began", "said to Nova over it"])
def test_what_he_was_heard_saying_to_nova_is_answered_and_the_music_ends_it_after(
        brain, connect, make_session, monkeypatch, quick_music, words, first):
    session, far, asked = _talking_on_a_drive(brain, connect, make_session, monkeypatch, words)
    loud = threading.Event()
    _open_microphone(far, after=1, talking=loud)
    assert wait_for(lambda: far.messages("listen"), seconds=TURNS)
    time.sleep(0.8)
    if first:
        loud.set()
        assert wait_for(lambda: len(brain.stt.made) == 2 and brain.stt.made[1].added, seconds=TURNS)
        time.sleep(0.2)
    _another_app_plays(session, far)
    loud.set()
    # The song goes on for as long as it likes, and his turn doesn't.
    assert wait_for(lambda: asked, seconds=TURNS)
    assert asked[0][0].endswith("hat about the ferry")
    assert wait_for(lambda: session._idle.is_set(), seconds=TURNS)
    assert brain.tts.said == ["Go ahead.", "It sails at noon."] and _sounds(far)[-1] == "not_heard.wav"


class _WordsLate(FakeTranscription):
    """Speech-to-text whose first words only come once the test lets them."""

    def __init__(self, text):
        super().__init__(text)
        self.caught_up = threading.Event()

    def words(self):
        return self.text if self.caught_up.is_set() else ""


def test_what_he_began_before_the_music_is_his_however_late_its_words_come(brain, connect, make_session, monkeypatch,
                                                                           quick_music):
    monkeypatch.setattr(session_module, "MUSIC_ENDS_AFTER", 2.0)
    monkeypatch.setattr(session_module, "MUSIC_TURN_MOST", 2.5)
    late = _WordsLate("What about the ferry")
    session, far, asked = _talking_on_a_drive(brain, connect, make_session, monkeypatch, late)
    loud = threading.Event()
    _open_microphone(far, after=1, talking=loud)
    assert wait_for(lambda: far.messages("listen"), seconds=TURNS)
    time.sleep(0.8)
    loud.set()
    assert wait_for(lambda: late.added, seconds=TURNS)
    _another_app_plays(session, far)
    time.sleep(1.4)
    late.caught_up.set()
    assert wait_for(lambda: asked, seconds=TURNS)
    assert asked[0][0] == "What about the ferry"
    assert wait_for(lambda: session._idle.is_set(), seconds=TURNS)


@pytest.mark.parametrize("said_as, rings", [
    (dict(message="Timer for ten minutes.", sound="timer_beep.wav", ringing=True), True),
    (dict(message="This is a reminder: feed the cat", ringing=True), True),
    (dict(message=None, sound="alarm_sound.wav", boost=True, ringing=True), True),
    (dict(message="Homelab: a disk is full."), False),
    (dict(message="Shall I keep going?", sound=None, volume_kind="general"), False),
    (dict(message=None, sound="ready.wav", volume_kind="general", ringing=True), False),
], ids=["a timer", "a reminder", "an alarm", "an alert or the article", "of a drive", "the ready sound"])
def test_an_announcement_says_whether_it_is_a_ring(brain, connect, make_session, said_as, rings):
    # The phone plays a ring as an alarm, and that goes to its own speaker too, with a car connected.
    satellite, far = connect("phone", machine="phone", push_to_talk=True)
    make_session(satellite).announce(**said_as)
    played = far.messages("play_sound") + far.messages("play_stream")
    assert len(played) == (said_as.get("sound", "chime") is not None) + (said_as["message"] is not None)
    assert [message["ring"] for message in played] == [rings] * len(played)


def test_a_routine_run_by_itself_isnt_a_ring_and_a_reply_says_nothing_of_it(brain, connect, make_session):
    satellite, far = connect("phone", machine="phone", push_to_talk=True)
    session = make_session(satellite)
    session.conversation = SimpleNamespace(start=lambda: None, run_routine=lambda routine: Reply(say="Good morning."))
    session.run_routine({"name": "Morning"})
    session._say("Okay.")
    assert [message.get("ring") for message in far.messages("play_stream")] == [False, None]


UPDATE = "Update Nova on every machine. Shall I?"


@pytest.fixture
def unlocked(brain, connect, make_session, tmp_path, monkeypatch):
    """
    Has a phone on a drive with big things unlocked, with the real approvals and Nova's own update as the big
    thing, as it needs no Claude. Given what's heard there, gives its session, its far end and the updates begun.
    """
    updates, stopped = [], []
    brain.update = SimpleNamespace(start=lambda name: updates.append(name) or "Updating. I'll be back in a minute.")
    brain.open_conversation = OpenConversation(lambda: {"enabled": True, "idle_minutes": 5})

    def make(*texts, how="car"):
        brain.driving = on_an_unlocked_drive(tmp_path)
        brain.approvals = Approvals(lambda: {}, PasskeyStore(str(tmp_path / "passkeys.json")), hold=brain.driving.hold,
                                    aloud=lambda name: session.actions.asked_aloud() and brain.driving.covers(name))
        stopped.append(brain.approvals)
        satellite, far = _on_a_drive(brain, connect, how, conversations=True)
        session = make_session(satellite)
        brain.sessions = {"phone": session}
        monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: {
            "response": "Yes to what?", "actions": [], "success": True})
        brain.stt.texts = list(texts)
        running(session)
        return session, far, updates
    yield make
    for each in stopped:
        each.stop()


def test_a_big_action_said_on_a_drive_is_read_back_and_a_yes_does_it(unlocked, brain):
    session, far, updates = unlocked("Update yourself.", "Yes.")
    far.answers = [said(before=0)]
    far.wake(said())
    assert wait_for(lambda: updates == ["phone"], seconds=TURNS)
    assert wait_for(lambda: brain.tts.said == [UPDATE, "Updating. I'll be back in a minute."])


def test_silence_after_the_read_back_is_a_no(unlocked, brain):
    session, far, updates = unlocked("Update yourself.", "", "Yes.")
    far.answers = [said(before=0)]
    far.wake(said())
    assert wait_for(lambda: len(brain.stt.made) == 2 and session._idle.is_set(), seconds=TURNS)
    # Woken again, a yes answers nothing.
    far.wake(said())
    assert wait_for(lambda: "Yes to what?" in brain.tts.said, seconds=TURNS)
    assert updates == []


@pytest.mark.parametrize("noise", ["", "He was never going to."])
def test_in_a_conversation_the_next_turn_alone_may_say_yes(unlocked, brain, noise):
    session, far, updates = unlocked("Let's talk.", "Update yourself.", "Yes.", "Update yourself.", noise, "Yes.")
    far.answers = [said(before=0, after=2) for _ in range(5)]
    far.wake(said())
    assert wait_for(lambda: updates == ["phone"], seconds=TURNS)
    # A cough, or the radio, uses the question up, and the yes after it is to nothing.
    assert wait_for(lambda: brain.tts.said[-1] == "Yes to what?" and len(brain.stt.made) >= 6, seconds=TURNS)
    assert brain.tts.said.count(UPDATE) == 2 and updates == ["phone"]
    _ended(session)


def test_what_nova_says_by_itself_after_the_read_back_lets_go_of_it(unlocked, brain):
    # The yes may be to that.
    session, far, updates = unlocked("Let's talk.", "Update yourself.", "Yes.")
    far.answers = [said(before=0, after=2)]
    heard = _open_microphone(far, after=2)
    far.wake(said())
    assert wait_for(lambda: UPDATE in brain.tts.said and len(far.messages("listen")) == 2, seconds=TURNS)
    assert session.announce("About the backup: shall I try it again?") is True
    heard.put(said(before=0, after=2))
    assert wait_for(lambda: "I haven't done that. Ask me again." in brain.tts.said, seconds=TURNS)
    assert updates == []
    _ended(session)


def test_end_driving_mode_is_said_before_the_phone_is_told(unlocked, brain):
    session, far, updates = unlocked("End hands-free.")
    far.wake(said())
    assert wait_for(lambda: far.messages("drive"), seconds=TURNS)
    assert far.messages("drive") == [{"type": "drive", "on": False, "big": False, "why": "said"}]
    assert brain.tts.said == ["Hands-free is off."] and not brain.driving.on("phone")
    kinds = [message["type"] for message, _ in far.received]
    assert kinds.index("stream_end") < kinds.index("drive")


def test_end_driving_pressed_in_a_conversation_is_said_within_the_phones_wait(unlocked, brain):
    session, far, updates = unlocked("Let's talk.", "")
    brain._lock = threading.RLock()
    far.wake(said())
    assert wait_for(lambda: len(far.messages("listen")) == 1, seconds=TURNS)
    # What the phone does: it says so, and records nothing more, whatever it is asked.
    far.say("drive_end", aloud=True)
    far.say("audio_end", reason="cancelled")
    satellite = session.satellite
    assert wait_for(lambda: not satellite.drive_messages.empty())
    assert DriveMessages(brain)._take_one(session)
    # It keeps the link for five seconds.
    assert wait_for(lambda: brain.tts.said[-1] == "Hands-free is off.", seconds=5)
    assert wait_for(lambda: far.messages("drive"))
    assert not brain.open_conversation.on_at("phone")


@pytest.mark.parametrize("answer, longer", [("Yes.", 1), ("Yeah.", 1), ("No.", 0), ("", 0), ("What time is it?", 0)])
def test_five_minutes_before_a_walks_end_it_asks_and_a_yes_gives_another(unlocked, brain, answer, longer):
    session, far, updates = unlocked(answer, how="walk")
    far.answers = [said(before=0)]
    session.ask_to_keep_going()
    assert wait_for(lambda: len(brain.stt.made) == 1 and session._idle.is_set(), seconds=TURNS)
    assert brain.tts.said[0] == "Shall I keep going?"
    assert len(far.messages("drive_longer")) == longer
    if answer.startswith("What"):
        # Anything else is a request like any other.
        assert brain.tts.said[1].startswith("It's ")


def test_a_walk_nearly_over_in_a_conversation_is_asked_about_in_it(unlocked, brain):
    session, far, updates = unlocked("Let's talk.", "Update yourself.", "Yes.", how="walk")
    far.answers = [said(before=0, after=2)]
    heard = _open_microphone(far, after=2)
    far.wake(said())
    assert wait_for(lambda: UPDATE in brain.tts.said and len(far.messages("listen")) == 2, seconds=TURNS)
    session.ask_to_keep_going()
    heard.put(said(before=0, after=2))
    # The yes is to that, never to what was read back before it.
    assert wait_for(lambda: far.messages("drive_longer"), seconds=TURNS)
    assert updates == []
    _ended(session)


def test_a_phone_has_no_player_and_its_answer_for_music_is_its_own(make_session, connect, brain):
    brain.rooms.seen("phone", True, "phone")
    brain.rooms.seen("pi", False, "pi")
    phone = make_session(connect("phone", machine="phone", push_to_talk=True)[0])
    pi = make_session(connect("pi")[0])
    assert phone.music_player is None
    assert phone.actions.no_music() == music.PHONE_MUSIC
    assert pi.actions.no_music() != music.PHONE_MUSIC


@pytest.mark.parametrize("app, machine, given", [(8, "phone", True), (7, "phone", False), (None, "pc", False)])
def test_only_a_phone_whose_app_knows_how_is_given_the_playlist_music_goes_there_in(
        make_session, connect, brain, monkeypatch, app, machine, given):
    asked = []
    monkeypatch.setattr(session_module, "make_player", lambda *args, **kwargs: asked.append(kwargs))
    brain.from_nova = object()
    brain.rooms.seen("bedroom", True, machine)
    make_session(connect(machine=machine, push_to_talk=True, **({"app": app} if app else {}))[0])
    assert ("from_nova" in asked[0]) is given and (not given or asked[0]["from_nova"] is brain.from_nova)


def test_a_phone_with_the_new_app_and_no_music_set_up_says_why_as_any_other_satellite(make_session, connect, brain):
    brain.from_nova = None
    brain.rooms.seen("phone", True, "phone")
    phone = make_session(connect("phone", machine="phone", push_to_talk=True, app=8)[0])
    pi = make_session(connect("bedroom")[0])
    assert phone.actions.no_music() == pi.actions.no_music() != music.PHONE_MUSIC
    # And so from anywhere else.
    brain.find_satellite = lambda said, here=None: ("phone", None)
    brain.session_for = {"bedroom": pi, "phone": phone}.get
    assert pi.actions.elsewhere("my phone") == (None, pi.actions.no_music())


def test_claude_is_told_what_came_of_music_at_the_phone_which_begins_later(make_session, connect, brain):
    brain.from_nova = None
    brain.rooms.seen("phone", True, "phone")
    phone = make_session(connect("phone", machine="phone", push_to_talk=True, app=8)[0])
    notes, said = [], []
    phone.llm.note = notes.append
    phone.announce = lambda message: said.append(message) or True
    player = SimpleNamespace(on_stopped=None, on_begun=None, close=lambda: None)
    phone._hear_when_stopped(player)
    player.on_stopped("Your phone's player didn't take it.")
    assert wait_for(lambda: said and notes)
    # Or he said "you have it now", and she thanked him for music which didn't play.
    assert notes == ['Of the music just asked for Nova has since said by herself: "Your phone\'s player didn\'t take it."']
    player.on_begun()
    assert notes[1:] == ["The music which waited for the user to give the access has begun by itself."]


def test_a_phone_isnt_asked_what_plays_to_tell_what_plays_in_a_room(make_session, connect, brain):
    # That is asked at every state sent, and a phone which may not see what plays would ask him for it each time.
    brain.from_nova = None
    brain.rooms.seen("phone", True, "phone")
    phone = make_session(connect("phone", machine="phone", push_to_talk=True, app=8)[0])
    asked = []
    phone.music_player = SimpleNamespace(current_track=lambda: asked.append("asked"), close=lambda: None)
    assert phone._own_song() is None and asked == []


def test_a_phone_can_skip_the_music_on_a_computer_it_names(make_session, connect, brain):
    brain.rooms.seen("phone", True, "phone")
    phone = make_session(connect("phone", machine="phone", push_to_talk=True)[0])
    pc = make_session(connect("pc")[0])
    skipped = []
    pc.actions.music = SimpleNamespace(needs_internet=False, skip=lambda: skipped.append("pc") or {
        "success": True, "message": "Skipped", "silent": True})
    brain.find_satellite = lambda said, here=None: ("pc", None)
    brain.session_for = {"phone": phone, "pc": pc}.get
    assert phone.actions.execute(Action("control_playback", {"action": "skip", "on": "my PC"})).ok
    assert skipped == ["pc"]
    # And with none named, there is none to skip here.
    assert phone.actions.execute(Action("control_playback", {"action": "skip"})).say == music.PHONE_MUSIC
    assert skipped == ["pc"]


@pytest.fixture
def pi_ringing(brain, monkeypatch):
    """An alarm ringing on the Pi ("bedroom"), which the clock dismisses where it's asked to."""
    ringing = {"bedroom"}

    def dismiss(satellite=None):
        ringing.discard(satellite)
        return {"success": True, "message": "Okay."}

    monkeypatch.setattr(brain.clock, "is_ringing", lambda satellite=None: satellite in ringing)
    monkeypatch.setattr(brain.clock, "dismiss", dismiss)
    return ringing


def test_stop_listening_while_the_pi_rings_stops_it_first(pi_and_pc, pi_ringing):
    # Muted with the alarm still going, the Pi couldn't hear "Nova, stop", and it would climb to full volume.
    pi = pi_and_pc.pi
    result = pi.actions.execute(pi.intents.match("Stop listening.")["actions"][0])
    assert (result.ok, result.say, result.confirm) == (True, "Stopped, and microphone muted.", "sound")
    assert result.sound == "mic_off.wav"
    assert pi_ringing == set() and pi.muted


def test_mute_at_the_pc_while_the_pi_rings_stops_it_first(pi_and_pc, pi_ringing, brain):
    pi, pc = pi_and_pc.pi, pi_and_pc.pc
    # "Stop listening": a plain "mute" at a PC which can reach Windows' sound asks which (20 Nov).
    result = pc.actions.execute(pc.intents.match("Stop listening.")["actions"][0])
    assert (result.ok, result.say, result.confirm) == (True, "Stopped, and the Pi's microphone is muted.", "sound")
    assert result.sound == "mic_off.wav"
    assert pi_ringing == set() and pi.muted and not pc.muted
    # A name he gave it keeps its own case mid-sentence.
    pi.set_muted(False)
    pi_ringing.add("bedroom")
    brain.rooms.set_called("bedroom", ["Bedroom Pi"])
    assert pc.actions.execute(Action("mute_microphone", {"muted": True})).say == \
        "Stopped, and Bedroom Pi's microphone is muted."


# The PC's own microphone in Windows (his rulings, 20 Nov)

@pytest.fixture
def windows_pc(pi_and_pc, monkeypatch):
    """The PC of pi_and_pc saying it can reach Windows' sound and microphone, which answer as Windows would."""
    pc = pi_and_pc.pc
    windows = SimpleNamespace(asked=[], mic_muted=False, muted=False)

    def ask_computer(action, **fields):
        windows.asked.append((action, fields))
        if action == "mic":
            windows.mic_muted = fields["mute"]
            return {"said": "Microphone muted." if fields["mute"] else "Microphone on.", "muted": fields["mute"]}
        windows.muted = fields.get("mute", windows.muted)
        return {"level": 40, "muted": windows.muted}

    monkeypatch.setattr(pc.satellite, "system_volume", True)
    monkeypatch.setattr(pc.satellite, "ask_computer", ask_computer)
    # "The Pi" names a satellite, as the brain would say.
    for session in (pi_and_pc.pi, pc):
        monkeypatch.setattr(session.intents, "names_satellite", lambda said: said == "the pi")
    # Claude, if asked, says only this.
    monkeypatch.setattr(pc.llm, "process_query", lambda text, **kwargs: {"response": "Claude's answer.",
                                                                          "actions": [], "success": True})
    pi_and_pc.windows = windows
    return pi_and_pc


def test_mute_the_mic_at_the_pc_mutes_windows_microphone_with_a_sound(windows_pc):
    pi, pc, windows = windows_pc.pi, windows_pc.pc, windows_pc.windows
    reply = pc.conversation.handle("Mute the mic.")
    assert (reply.say, reply.sounds) == ("", [("mic_off.wav", "general")])
    assert windows.asked == [("mic", {"mute": True, "minutes": 60})] and windows.mic_muted
    # Nova's own listening, on the Pi and the PC, is left alone.
    assert not pi.muted and not pc.muted
    reply = pc.conversation.handle("Unmute the microphone.")
    assert (reply.say, reply.sounds) == ("", [("mic_on.wav", "general")])
    assert windows.asked[-1] == ("mic", {"mute": False}) and not windows.mic_muted


@pytest.mark.parametrize("answer", ["The mic.", "mic", "Microphone.", "the microphone please", "Nova, mute the mic."])
def test_plain_mute_at_the_pc_asks_and_the_mic_answer_mutes_windows_microphone(windows_pc, answer):
    pc, windows = windows_pc.pc, windows_pc.windows
    asked = pc.conversation.handle("Mute.")
    assert asked.say == "The microphone or the sound?" and asked.listen_again
    assert windows.asked == []
    # The answer, heard without the wake word.
    reply = pc.conversation.handle(answer, follow_up=True)
    assert (reply.say, reply.sounds) == ("", [("mic_off.wav", "general")])
    assert windows.asked == [("mic", {"mute": True, "minutes": 60})]
    assert not windows_pc.pi.muted


@pytest.mark.parametrize("answer", ["The audio.", "sound", "Audio please.", "the sound"])
def test_plain_mute_at_the_pc_asks_and_the_audio_answer_mutes_windows_sound(windows_pc, answer):
    pc, windows = windows_pc.pc, windows_pc.windows
    pc.conversation.handle("Mute.")
    reply = pc.conversation.handle(answer, follow_up=True)
    # The satellite sounds it before Windows mutes, so the brain adds neither words nor a sound.
    assert (reply.say, reply.sounds) == ("", []) and windows.asked == [("volume", {"mute": True})]


def test_mute_the_sound_at_the_pc_leaves_the_sound_to_the_satellite_and_unmute_plays_mic_on(windows_pc):
    pc, windows = windows_pc.pc, windows_pc.windows
    reply = pc.conversation.handle("Mute the sound.")
    assert (reply.say, reply.sounds) == ("", []) and windows.asked == [("volume", {"mute": True})]
    reply = pc.conversation.handle("Unmute the audio.")
    assert (reply.say, reply.sounds) == ("", [("mic_on.wav", "general")])
    assert windows.asked[-1] == ("volume", {"mute": False})


def test_mute_the_sound_at_the_pi_sounds_as_the_microphone_does(windows_pc):
    pi = windows_pc.pi
    level = []
    pi.actions.music = SimpleNamespace(get_volume=lambda: 60, is_playing=lambda: False,
                                       set_volume=lambda value: level.append(value) or {"success": True, "message": "ok"})
    reply = pi.conversation.handle("Mute the sound.")
    assert reply.sounds == [("mic_off.wav", "general")] and reply.say == ""
    reply = pi.conversation.handle("Unmute the sound.")
    assert reply.sounds == [("mic_on.wav", "general")] and reply.say == ""


@pytest.mark.parametrize("said", ["Unmute everything.", "Unmute all.", "Unmute both."])
def test_unmute_everything_at_the_pc_unmutes_the_mic_and_the_sound_with_one_sound(windows_pc, said):
    pc, windows = windows_pc.pc, windows_pc.windows
    reply = pc.conversation.handle(said)
    assert windows.asked == [("mic", {"mute": False}), ("volume", {"mute": False})]
    assert (reply.say, reply.sounds) == ("", [("mic_on.wav", "general")])


def test_everything_answers_the_question_of_a_plain_unmute_but_not_a_mute(windows_pc):
    pc, windows = windows_pc.pc, windows_pc.windows
    assert pc.conversation.handle("Unmute.").say == "The microphone or the sound?"
    reply = pc.conversation.handle("both", follow_up=True)
    assert windows.asked == [("mic", {"mute": False}), ("volume", {"mute": False})]
    assert (reply.say, reply.sounds) == ("", [("mic_on.wav", "general")])
    # No "mute everything": it isn't an answer to "Mute.".
    windows.asked.clear()
    assert pc.conversation.handle("Mute.").say == "The microphone or the sound?"
    pc.conversation.handle("everything", follow_up=True)
    assert ("mic", {"mute": True, "minutes": 60}) not in windows.asked


def test_unmute_everything_says_which_half_failed(windows_pc, monkeypatch):
    pc = windows_pc.pc
    real = pc.satellite.ask_computer
    broken = {"mic"}
    monkeypatch.setattr(pc.satellite, "ask_computer",
                        lambda action, **fields: {"error": "No."} if action in broken else real(action, **fields))
    reply = pc.conversation.handle("Unmute everything.")
    assert reply.sounds == [] and reply.say == "The sound is on, but I couldn't unmute the microphone."
    broken.clear()
    broken.add("volume")
    reply = pc.conversation.handle("Unmute everything.")
    assert reply.sounds == [] and reply.say == "The microphone is on, but I couldn't unmute the sound."
    broken.add("mic")
    assert pc.conversation.handle("Unmute everything.").say == "I couldn't unmute the microphone or the sound."


def test_unmute_everything_is_not_a_phrase_away_from_the_pc(windows_pc):
    # At the Pi there's no Windows to unmute: it isn't taken for the local rule.
    actions = windows_pc.pi.intents.match("Unmute everything.")
    assert actions is None or all(action.tool != "unmute_everything" for action in actions["actions"])


def test_plain_unmute_at_the_pc_asks_too(windows_pc):
    pc, windows = windows_pc.pc, windows_pc.windows
    assert pc.conversation.handle("Unmute.").say == "The microphone or the sound?"
    reply = pc.conversation.handle("the mic", follow_up=True)
    assert reply.sounds == [("mic_on.wav", "general")] and windows.asked == [("mic", {"mute": False})]
    assert pc.conversation.handle("Unmute.").say == "The microphone or the sound?"
    reply = pc.conversation.handle("audio", follow_up=True)
    assert windows.asked[-1] == ("volume", {"mute": False})
    assert (reply.say, reply.sounds) == ("", [("mic_on.wav", "general")])


def test_anything_else_said_back_to_which_is_a_fresh_request(windows_pc):
    pc, windows = windows_pc.pc, windows_pc.windows
    pc.conversation.handle("Mute.")
    assert pc.conversation.handle("What's the capital of France?", follow_up=True).say == "Claude's answer."
    assert windows.asked == []
    # And it's gone: "the mic" now is no answer to anything.
    pc.conversation.handle("the mic", follow_up=True)
    assert windows.asked == []


def test_stop_listening_and_a_device_named_at_the_pc_are_unchanged(windows_pc):
    pi, pc, windows = windows_pc.pi, windows_pc.pc, windows_pc.windows
    reply = pc.conversation.handle("Stop listening.")
    assert reply.sounds == [("mic_off.wav", "general")] and pi.muted
    pc.conversation.handle("Unmute the Pi.")
    assert not pi.muted
    pc.conversation.handle("Mute the Pi.")
    assert pi.muted
    assert windows.asked == []


def test_plain_mute_at_the_pc_stops_the_pi_ringing_in_its_room_rather_than_asking(windows_pc, brain, monkeypatch):
    pi, pc, windows = windows_pc.pi, windows_pc.pc, windows_pc.windows
    ringing = {"bedroom"}
    monkeypatch.setattr(brain, "room_of", lambda name: [name] + [other for other in ("pc", "bedroom") if other != name])
    # The actions were given the brain's as the session was made, before this one.
    monkeypatch.setattr(pc.actions, "room_of", brain.room_of)
    monkeypatch.setattr(brain.clock, "is_ringing", lambda satellite=None: bool(ringing & set(
        satellite if isinstance(satellite, list) else [satellite])))

    def dismiss(satellite=None):
        ringing.clear()
        return {"success": True, "message": "Okay."}

    monkeypatch.setattr(brain.clock, "dismiss", dismiss)
    reply = pc.conversation.handle("Mute.")
    assert reply.say != "The microphone or the sound?" and not reply.listen_again
    assert ringing == set() and windows.asked == [] and not pi.muted


def test_plain_mute_at_the_pi_still_mutes_the_pi(windows_pc):
    pi, windows = windows_pc.pi, windows_pc.windows
    reply = pi.conversation.handle("Mute.")
    assert reply.sounds == [("mic_off.wav", "general")] and pi.muted and windows.asked == []


def test_an_older_pc_satellite_which_doesnt_know_mic_says_so(windows_pc, monkeypatch):
    pc = windows_pc.pc
    monkeypatch.setattr(pc.satellite, "ask_computer", lambda action, **fields: {
        "error": "I can't do that on this computer."})
    assert pc.conversation.handle("Mute the mic.").say == "I can't do that on this computer."


def test_claude_changes_a_setting_outright_only_when_its_named_as_the_voice_settings_see_it(pi_and_pc, brain):
    named = pi_and_pc.pi.llm.names_setting
    assert not named("timers.snooze_minutes", "a longer snooze"), "with no settings page"
    brain.voice_settings = SimpleNamespace(names=lambda setting, said: (setting, said) == ("timers.snooze_minutes", "snooze"))
    assert named("timers.snooze_minutes", "snooze") and not named("timers.snooze_minutes", "the lamp")


def _going_off(brain, satellite):
    """An alarm of the brain's going off on a satellite, on its clock itself."""
    brain.clock.set_alarm(7, 0, None, satellite=satellite)
    for alarm in brain.clock._alarms.values():
        alarm["due_at"] = time.time() - 1
    brain.clock._tick(time.time())
    assert brain.clock.is_ringing(satellite=satellite)


def test_a_snooze_said_at_the_satellite_ringing_rings_there_again(pi_and_pc, brain):
    pi = pi_and_pc.pi
    assert pi.intents.match("Snooze.") is None
    _going_off(brain, "bedroom")
    pi.conversation.start(brain.clock.ringing_state(satellite="bedroom"))
    reply = pi.conversation.handle("Snooze for five minutes.")
    assert (reply.say, reply.claude_answered) == ("Snoozed for 5 minutes.", False)
    [alarm] = brain.clock._alarms.values()
    assert not brain.clock.is_ringing() and alarm["satellite"] == "bedroom"
    assert 290 < alarm["due_at"] - time.time() <= 300


def test_unmute_leaves_a_ring_alone(pi_and_pc, pi_ringing):
    pi_and_pc.pi.set_muted(True)
    result = pi_and_pc.pc.actions.execute(Action("mute_microphone", {"muted": False, "where": "the Pi"}))
    assert (result.say, result.sound) == ("The Pi's microphone is on.", "mic_on.wav") and pi_ringing == {"bedroom"}


def test_mute_a_satellite_not_connected_says_so(pi_and_pc, brain):
    pi, pc = pi_and_pc.pi, pi_and_pc.pc
    brain.session_for = {"pc": pc}.get
    result = pc.actions.execute(Action("mute_microphone", {"muted": True}))
    assert (result.ok, result.say) == (False, "Nova isn't running on the Pi.")
    result = pc.actions.execute(Action("mute_microphone", {"muted": False, "where": "the Pi"}))
    assert (result.ok, result.say) == (False, "Nova isn't running on the Pi.")
    # Words naming no satellite say what there is.
    result = pc.actions.execute(Action("mute_microphone", {"muted": True, "where": "the toaster"}))
    assert not result.ok and result.say.startswith("You don't have a satellite called the toaster.")
    assert not pi.muted


# Muting during a conversation

@pytest.mark.parametrize("how", ["switch", "voice", "from the pc"])
def test_muting_ends_the_conversation_at_the_pi(pi_and_pc, brain, how):
    # Nova's own mute, however it's done - Home Assistant's switch and the settings page, "stop listening"
    # there, or the Pi named from the PC - ends one there, as it was his doing.
    pi, pc = pi_and_pc.pi, pi_and_pc.pc
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    brain.open_conversation.start("bedroom")
    if how == "switch":
        pi._device_controls().set_muted(True)
    elif how == "voice":
        pi.actions.execute(Action("mute_microphone", {"muted": True}))
    else:
        pc.actions.execute(Action("mute_microphone", {"muted": True, "where": "the Pi"}))
    assert pi.muted and brain.open_conversation.satellite is None and pi._ended_by == "muted"
    # Unmuting starts nothing, and a mute where none is on ends nothing elsewhere.
    pi.set_muted(False)
    brain.open_conversation.start("pc")
    pi.set_muted(True)
    assert brain.open_conversation.on_at("pc")


def test_muting_ends_the_conversation_at_the_pc(windows_pc, brain):
    # At a computer it's Windows' own microphone which hears him.
    pc, windows = windows_pc.pc, windows_pc.windows
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    brain.open_conversation.start("pc")
    pc.conversation.handle("Mute the mic.")
    assert windows.mic_muted and brain.open_conversation.satellite is None and pc._ended_by == "muted"
    # Unmuting it ends nothing.
    brain.open_conversation.start("pc")
    pc.conversation.handle("Unmute the microphone.")
    assert not windows.mic_muted and brain.open_conversation.on_at("pc")


def test_a_muted_pi_refuses_a_conversation_and_a_muted_pc_doesnt(brain, connect, make_session, monkeypatch):
    # Only typing in Home Assistant can ask the Pi for one while it's muted, and nothing would hear him. The
    # PC unmutes Windows' microphone for one itself, as it does for a press.
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    pi = make_session(connect("bedroom", conversations=True)[0])
    pc = make_session(connect("pc", conversations=True)[0])
    monkeypatch.setattr(pc.satellite, "push_to_talk", True)
    pi.set_muted(True)
    assert pi.conversation.handle("Let's talk.").say == "The microphone's muted."
    assert brain.open_conversation.satellite is None
    pc.set_muted(True)
    assert pc.conversation.handle("Let's talk.").say == "Go ahead."
    assert brain.open_conversation.on_at("pc")


def test_muting_a_running_conversation_ends_it_with_the_falling_sound_and_nothing_said(brain, connect,
                                                                                       make_session):
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."))
    brain.stt.texts = ["Hello."]
    _sending_quiet(pi)
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("listen"))
    session.set_muted(True)
    assert wait_for(lambda: session._idle.is_set())
    recording = pi.messages("listen")[0]["recording"]
    assert any(message.get("recording") == recording for message in pi.messages("stop_listening"))
    assert brain.tts.said == ["Okay."] and _sounds(pi)[-1] == "not_heard.wav"
    assert [message["on"] for message in pi.messages("conversation")] == [True, False]


def test_volumes_are_kept_per_satellite_and_sent_to_it(brain, connect, make_session):
    bedroom, bedroom_pi = connect("bedroom", "bedroom-pi")
    kitchen, kitchen_pi = connect("kitchen", "kitchen-pi")
    in_bedroom, in_kitchen = make_session(bedroom), make_session(kitchen)

    # Changed by voice, and from Home Assistant.
    in_kitchen.actions.execute(Action("set_volume", {"category": "alarm", "level": 30}))
    in_kitchen._device_controls().set_volume("general", 40)

    assert (in_kitchen.volume.percent("general"), in_kitchen.volume.percent("alarm")) == (40, 30)
    assert (in_bedroom.volume.percent("general"), in_bedroom.volume.percent("alarm")) == (70, 100)
    assert wait_for(lambda: len(kitchen_pi.messages("state")) == 2)
    assert kitchen_pi.messages("state")[-1]["volumes"] == {"general": 0.4, "alarm": 0.3, "music": 0.5}
    assert bedroom_pi.messages("state") == []
    assert make_session(connect("kitchen", "kitchen-pi")[0]).volume.percent("alarm") == 30
    assert os.path.exists(os.path.join(paths.DATA_DIR, "volume-kitchen.json"))


def test_only_whats_ringing_on_a_satellite_is_heard_or_stopped_there(brain, connect, make_session):
    # With a second satellite, saying "stop" in the kitchen dismissed the bedroom's
    # timer, which nobody there could hear - as did asking it anything at all, and its
    # Stop in Home Assistant.
    bedroom, _ = connect("bedroom", "bedroom-pi")
    kitchen, kitchen_pi = connect("kitchen", "kitchen-pi")
    make_session(bedroom)
    in_kitchen = make_session(kitchen)
    brain.clock.set_timer(60, satellite="bedroom")
    brain.clock._tick(time.time() + 61)
    running(in_kitchen)

    # The bedroom's timer is the only thing ringing, so still ringing means it is.
    brain.stt.texts = ["Stop.", "What time is it?"]
    kitchen_pi.wake(said())
    assert wait_for(lambda: len(kitchen_pi.messages("allow")) == 1)
    assert brain.clock.is_ringing()
    kitchen_pi.wake(said())
    assert wait_for(lambda: len(kitchen_pi.messages("allow")) == 2)
    assert brain.clock.is_ringing()
    in_kitchen._device_controls().stop()
    assert brain.clock.is_ringing()


def _pc_handing_its_timers_to_the_pi(brain, connect, make_session):
    """
    The Pi ("bedroom", the default) and the PC, with no room known for either - as with no Home Assistant -
    so what's set at the PC rings on the Pi, as the real Brain sends it. Returns the PC's session and its link.
    """
    brain.ring_on = MethodType(Brain.ring_on, brain)
    brain.away = MethodType(Brain.away, brain)
    brain.default_satellite = lambda: "bedroom"
    brain.satellites = lambda: ["bedroom", "pc"]
    brain.rooms.seen("bedroom", False, "pi", False)
    brain.rooms.seen("pc", True, "pc", False)
    pc, pc_link = connect("pc", "pc.local")
    brain.sessions = {"bedroom": make_session(connect()[0]), "pc": make_session(pc)}
    return brain.sessions["pc"], pc_link


def test_stop_at_the_pc_reaches_the_timer_it_handed_to_the_pi_with_no_room_known(brain, connect, make_session):
    # Without Home Assistant nothing says the two share a room, so "stop" at the PC asked only about the PC
    # and said "Nothing's going off." while the Pi rang the timer set there.
    in_pc, pc_link = _pc_handing_its_timers_to_the_pi(brain, connect, make_session)
    assert in_pc.actions.execute(Action("set_timer", {"duration_seconds": 60})).ok
    brain.clock._tick(time.time() + 61)
    assert brain.clock.is_ringing(satellite="bedroom")
    running(in_pc)

    brain.stt.texts = ["Stop."]
    pc_link.wake(said())
    assert wait_for(lambda: len(pc_link.messages("allow")) == 1)
    assert not brain.clock.is_ringing()


def test_acknowledging_at_the_pc_reaches_the_timer_it_handed_to_the_pi(brain, connect, make_session):
    # The same through Claude's tool, for "okay, thanks" and the like.
    in_pc, _ = _pc_handing_its_timers_to_the_pi(brain, connect, make_session)
    in_pc.actions.execute(Action("set_timer", {"duration_seconds": 60}))
    brain.clock._tick(time.time() + 61)
    result = in_pc.actions.execute(Action("dismiss_timer", {}))
    assert result.ok and not brain.clock.is_ringing()


def test_the_device_is_named_from_the_satellites_hostname(brain, connect, make_session, monkeypatch):
    # The brain runs it now, and the Pi's device - and with it the room Home Assistant
    # has it in - has to stay the one it always was.
    monkeypatch.setattr(ha_device.socket, "gethostname", lambda: "nova")
    brain.config.data["mqtt"] = {"host": "192.168.1.20", "port": 1883, "username": "nova", "name": "Nova"}
    satellite, _ = connect("bedroom", "home-assistant.local")
    assert make_session(satellite).device.identifier == "nova_home_assistant"


def test_the_device_says_the_satellites_machine_and_its_release(brain, connect, make_session, monkeypatch):
    monkeypatch.setattr(ha_device.socket, "gethostname", lambda: "nova")
    commit = "0123456789abcdef0123456789abcdef01234567"
    monkeypatch.setattr(session_module, "release", lambda project, version: "0.9.9" if version == commit else None)
    brain.config.data["mqtt"] = {"host": "192.168.1.20", "port": 1883, "username": "nova", "name": "Nova"}
    satellite, _ = connect("pc", "desktop-pc")
    satellite.machine, satellite.version = "pc", commit
    found = make_session(satellite).device.discovery()["dev"]
    assert (found["name"], found["mdl"], found["sw"]) == ("Nova", "Windows PC", "0.9.9")
    # A commit the brain hasn't got is named by its first seven characters.
    satellite, _ = connect("mac", "a-mac")
    satellite.machine, satellite.version = "mac", "fedcba9876543210fedcba9876543210fedcba98"
    found = make_session(satellite).device.discovery()["dev"]
    assert (found["mdl"], found["sw"]) == ("Mac", "fedcba9")


def test_two_satellites_on_machines_of_one_name_are_two_devices_in_home_assistant(
        brain, connect, make_session, monkeypatch, caplog):
    # Two Pis left on Raspberry Pi OS's own "raspberrypi" were one device, with one MQTT client id,
    # so the broker dropped each as the other connected, for ever. The second is named by itself.
    monkeypatch.setattr(ha_device.socket, "gethostname", lambda: "nova")
    brain.config.data["mqtt"] = {"host": "192.168.1.20", "port": 1883, "username": "nova", "name": "Nova"}
    kitchen = make_session(connect("kitchen", "raspberrypi")[0])
    brain.connected_sessions = lambda: [kitchen]
    with caplog.at_level(logging.WARNING):
        bedroom = make_session(connect("bedroom", "raspberrypi.local")[0])
    assert kitchen.device.identifier == "nova_raspberrypi" and bedroom.device.identifier == "nova_bedroom"
    # Each kept, so a removal while it's away can still take it out of Home Assistant.
    assert (brain.rooms.device_id("kitchen"), brain.rooms.device_id("bedroom")) == ("nova_raspberrypi", "nova_bedroom")
    told = [record.getMessage() for record in caplog.records if "raspberrypi" in record.getMessage()]
    assert len(told) == 1 and "kitchen" in told[0] and "bedroom" in told[0]
    # Kept: connecting first after a restart, it's still the device it became, and nothing more is said.
    brain.connected_sessions = lambda: []
    caplog.clear()
    with caplog.at_level(logging.WARNING):
        again = make_session(connect("bedroom", "raspberrypi")[0])
    assert again.device.identifier == "nova_bedroom"
    assert not [record for record in caplog.records if "raspberrypi" in record.getMessage()]


def test_a_satellite_new_to_the_brain_asks_home_assistant_for_entity_ids_named_after_it(
        brain, connect, make_session, monkeypatch):
    monkeypatch.setattr(ha_device.socket, "gethostname", lambda: "nova")
    brain.config.data["mqtt"] = {"host": "192.168.1.20", "port": 1883, "username": "nova", "name": "Nova"}
    brain.rooms.seen("kitchen", False, "pi")
    satellite, _ = connect("kitchen", "raspberrypi")
    announced = make_session(satellite).device.discovery()["cmps"]
    assert announced["ask"]["default_entity_id"] == "text.nova_kitchen_ask"
    assert announced["status"]["default_entity_id"] == "sensor.nova_kitchen_status"


def test_a_satellite_the_brain_knew_before_keeps_the_entity_ids_home_assistant_gave_it(
        brain, connect, make_session, monkeypatch, tmp_path):
    # His satellites are in the rooms file a brain from before wrote: Home Assistant has their
    # entities, under ids his dashboard reads, so each asks for exactly what it always did.
    monkeypatch.setattr(ha_device.socket, "gethostname", lambda: "nova")
    (tmp_path / "kept.json").write_text(json.dumps({"bedroom": {"push_to_talk": False, "area": "Bedroom",
                                                                "machine": "pi"}}))
    brain.rooms = SatelliteRooms(str(tmp_path / "kept.json"))
    brain.config.data["mqtt"] = {"host": "192.168.1.20", "port": 1883, "username": "nova", "name": "Nova"}
    satellite, _ = connect("bedroom", "home-assistant.local", conversations=True)
    device = make_session(satellite).device
    announced = device.discovery()["cmps"]
    asked = {control: settings.get("default_entity_id") for control, settings in announced.items() if len(settings) > 1}
    assert device.identifier == "nova_home_assistant"
    assert {control: entity for control, entity in asked.items() if entity} == {
        "ask": "text.nova_ask", "say": "text.nova_say", "add_timer": "text.nova_add_timer",
        "add_alarm": "text.nova_add_alarm"}
    assert {settings["unique_id"] for settings in announced.values() if len(settings) > 1} == {
        f"nova_home_assistant_{control}" for control in asked}


# Things which go off by themselves

def test_an_alert_is_said_like_a_timer_and_can_then_be_sent_on(make_session):
    from voice_assistant.ntfy import Alert

    session = make_session()
    announced = []
    session.announce = lambda message, **kwargs: announced.append(message)
    session.alert(Alert("homelab", "Backup failed", "Error 5."))

    assert announced == ["Homelab: Backup failed"]
    assert session.actions.last_answer == ("Backup failed", "Backup failed. Error 5.")


def test_asked_for_music_with_none_set_up_it_says_what_is_missing_and_where_it_goes(brain, make_session):
    session = make_session()
    play = Action("play_music", {"query": "Drake"})
    assert session.actions.execute(play).say == (
        "Music needs a music player, which isn't set up. Choose Navidrome or Spotify on the settings page, under Music.")

    brain.config.data["music"] = {"player": "navidrome"}
    assert session.actions.execute(play).say == (
        "Music needs Navidrome, which isn't set up. Add its address on the settings page, under Music.")


class StoppingPlayer:
    """A player which can stop the music by itself, as Nova's own Navidrome player does when Navidrome goes."""

    on_stopped = None

    def close(self):
        pass


def test_music_which_stopped_by_itself_is_said_as_an_alert_is(make_session, monkeypatch):
    player = StoppingPlayer()
    monkeypatch.setattr(session_module, "make_player", lambda config, speaker, volume, **kwargs: player)
    session = make_session()
    announced = []
    session.announce = lambda message, **kwargs: announced.append(message) or True

    player.on_stopped("I can't reach Navidrome, so the music has stopped.")

    assert wait_for(lambda: announced) and announced == ["I can't reach Navidrome, so the music has stopped."]


@pytest.mark.parametrize("title, said", [
    ("Homelab: 1 issue", "Homelab: 1 issue"),
    ("homelab backup failed", "homelab backup failed"),
    ("Homelabs compared", "Homelab: Homelabs compared"),
])
def test_an_alert_which_names_its_topic_already_doesnt_have_it_said_twice(make_session, title, said):
    from voice_assistant.ntfy import Alert

    session = make_session()
    announced = []
    session.announce = lambda message, **kwargs: announced.append(message)
    session.alert(Alert("homelab", title, "Error 5."))

    assert announced == [said]


def test_a_routine_run_by_itself_waits_its_turn_and_is_said_as_an_announcement(brain, make_session):
    # So the wake word stops it, as it does a timer's.
    session = make_session()
    played, sounds, happened = [], [], []
    session.music = SimpleNamespace(hold=lambda: happened.append("held"),
                                    release=lambda after=0: happened.append("let go"))
    session.conversation = SimpleNamespace(
        start=lambda: happened.append("started"),
        run_routine=lambda routine: Reply(say="It's sunny.", sounds=[("success_chime.wav", "general")]))
    session._play_sound = lambda sound, volume=None: sounds.append(sound)
    session._play_announcement = lambda playback, still_wanted=None: None
    session.speaker = SimpleNamespace(play_stream=lambda stream, rate, volume, kind, ring: played.append(kind),
                                      close=lambda: None)
    brain.tts = SimpleNamespace(stream=lambda message: played.append(message), sample_rate=22050)

    session.run_routine({"name": "Good morning", "steps": ["what's the weather"]})

    assert sounds == ["success_chime.wav"] and played == ["It's sunny.", "announcement"]
    assert happened == ["held", "started", "let go"] and session.activity == "idle"


def test_a_routine_run_by_itself_leaves_whats_noted_for_the_users_next_turn(brain, make_session):
    # That they began over Nova's last reply, say, which is about their next message, not a step of the routine.
    session = make_session()
    session.music = SimpleNamespace(hold=lambda: None, release=lambda after=0: None)

    def run(routine):
        session.llm.remember("what's the weather", "It's sunny.")
        return Reply()

    session.conversation = SimpleNamespace(start=lambda: None, run_routine=run)
    session.llm.note("The user began speaking before your last reply had finished.")
    session.run_routine({"name": "Good morning", "steps": ["what's the weather"]})
    assert "notes" not in session.llm.history[-1]
    session.llm.remember("thanks", "Okay.")
    assert session.llm.history[-1]["notes"] == ["The user began speaking before your last reply had finished."]


def test_a_routine_run_by_itself_drops_the_note_about_an_offered_article(brain, make_session):
    session = make_session()
    session.music = SimpleNamespace(hold=lambda: None, release=lambda after=0: None)
    session.conversation.run_routine = lambda routine: session.llm.remember("what's the weather", "Sunny.") or Reply()
    session.conversation.offer_article()
    session.run_routine({"name": "Good morning", "steps": ["what's the weather"]})
    # Its start() ended the question, so the note must not head the user's next message.
    session.llm.remember("thanks", "Okay.")
    assert "notes" not in session.llm.history[-1] and session.conversation.asked_first is None


def test_a_line_said_first_isnt_said_over_a_request_already_begun(brain, connect, make_session):
    # "Let me think about that." while the wake word's recording is under way at the Pi, which doesn't stop a reply
    # over it as a computer stops one over a press's - it would be said over the user's words.
    session = make_session(connect()[0])
    said = []
    session._say = lambda message, **kwargs: said.append(message)
    session.satellite.wakes.put({"talked_over": False, "pre_roll": 0, "feed": AudioFeed()})
    session._say_first("Let me think about that.")
    assert said == []
    session.satellite.wakes.get_nowait()
    session._say_first("Let me think about that.")
    assert said == ["Let me think about that."]


# For the settings page

def test_a_volume_beep_from_the_settings_page_stops_the_last_one(make_session):
    # Dragging a slider plays one at every step, which mustn't pile up.
    class Beep:
        def __init__(self, level):
            self.level, self.stopped = level, False

        def stop(self):
            self.stopped = True

    session = make_session()
    played = []
    session.speaker = SimpleNamespace(play_file=lambda path, volume: played.append(Beep(volume)) or played[-1],
                                      close=lambda: None)

    session.boop(0.3)
    session.boop(0.6)

    assert [beep.level for beep in played] == [0.3, 0.6]
    assert played[0].stopped and not played[1].stopped


def test_hear_it_is_said_at_the_speed_given_unless_nova_is_in_a_conversation(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    assert session.hear_voice(1.25)
    assert wait_for(lambda: pi.messages("stream_end"))
    assert brain.tts.said == [session_module.HEAR_IT] and brain.tts.speeds == [1.25]
    assert [message["kind"] for message in pi.messages("play_stream")] == ["reply"]
    # Nothing is listened for after it, as it isn't a question.
    assert not pi.messages("listen")

    session._idle.clear()
    assert not session.hear_voice(1.0)
    assert brain.tts.said == [session_module.HEAR_IT]


def test_each_sound_plays_as_chosen_in_the_settings(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    brain.config.apply({("sounds", "alarm_sound"): "calm bell", ("sounds", "chime_sound"): "drop of water",
                        ("sounds", "volume_sound"): "two pips"})
    session.announce(None, "alarm_sound.wav", boost=True, start=4.0, length=2.0, ringing=True)
    session._play_sound("success_chime.wav")
    session.boop(0.5)
    session._play_sound("listening.wav")
    assert [message["name"] for message in pi.messages("play_sound")] == [
        "alarm_sound.b.wav", "success_chime.c.wav", "volume_beep.b.wav", "listening.wav"]


def test_the_chime_for_done_plays_as_much_louder_as_its_set_and_hear_it_does_too(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    session.volume.set("general", 40)
    brain.config.apply({("sounds", "chime_loudness"): 150})
    # As a reply plays it, and at the volume it's played at otherwise.
    session._play_sound("success_chime.wav", volume=session.volume.get("general"))
    session._play_sound("success_chime.wav")
    session._play_sound("listening.wav")
    assert session.hear_sound("success_chime.wav", "drop of water")
    assert wait_for(lambda: len(pi.messages("play_sound")) == 4)
    assert [message["volume"] for message in pi.messages("play_sound")] == pytest.approx([0.6, 0.6, 0.4, 0.6])


def test_a_sound_is_heard_from_the_page_before_its_saved_unless_nova_is_busy(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    pi.held_sounds = {"alarm_sound.c.wav"}
    assert session.hear_sound("alarm_sound.wav", "digital clock")
    assert wait_for(lambda: pi.messages("play_sound"))
    (played,) = pi.messages("play_sound")
    # At the volume an alarm begins from, and only a few seconds of it.
    assert (played["name"], played["volume"], played["length"]) == (
        "alarm_sound.c.wav", session.volume.get("alarm"), session_module.HEAR_SECONDS)
    # Not over the last one, nor a conversation.
    assert not session.hear_sound("volume_beep.wav", "two pips") and not session.hear_voice(1.0)
    pi.say("played", id=played["id"])
    assert wait_for(lambda: session._last_hearing.done)
    session._idle.clear()
    assert not session.hear_sound("volume_beep.wav", "two pips")
    assert len(pi.messages("play_sound")) == 1


def test_hear_it_isnt_said_over_an_announcement(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    # Held playing, as a satellite part way through it would be.
    pi.held = {1}
    threading.Thread(target=session.announce, args=("Your phone's battery is down to 5%.",), daemon=True).start()
    assert wait_for(lambda: pi.messages("stream_end"))
    assert not session.hear_voice(1.25)
    assert session_module.HEAR_IT not in brain.tts.said


def test_hear_it_isnt_said_over_a_routine(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = SimpleNamespace(start=lambda: None, run_routine=lambda routine: Reply(say="It's sunny."))
    pi.held = {1}
    threading.Thread(target=session.run_routine, args=({"name": "Good morning", "steps": []},), daemon=True).start()
    assert wait_for(lambda: pi.messages("stream_end"))
    assert not session.hear_voice(1.25)
    assert session_module.HEAR_IT not in brain.tts.said


def test_hear_it_isnt_said_over_anything_ringing(brain, connect, make_session, monkeypatch):
    # Least of all an alarm, between its bursts as much as during them.
    satellite, pi = connect()
    session = make_session(satellite)
    ringing = ["kitchen"]
    monkeypatch.setattr(brain.clock, "is_ringing", lambda satellite=None: satellite in ringing)
    assert session.hear_voice(1.25)
    assert wait_for(lambda: pi.messages("stream_end"))

    ringing.append("bedroom")
    assert not session.hear_voice(1.25)
    assert brain.tts.said == [session_module.HEAR_IT]


def test_hear_it_isnt_said_over_the_last_one(brain, connect, make_session):
    # Pressed again while it's still being said.
    satellite, pi = connect()
    session = make_session(satellite)
    pi.held = {1}
    assert session.hear_voice(1.25)
    assert wait_for(lambda: pi.messages("stream_end"))
    assert not session.hear_voice(1.0)

    pi.say("played", id=pi.messages("play_stream")[0]["id"])
    assert wait_for(lambda: session._last_hearing.done)
    assert session.hear_voice(1.0)
    assert brain.tts.speeds == [1.25, 1.0]


def test_what_nova_is_doing_is_kept_for_the_settings_page(brain, make_session, monkeypatch):
    session = make_session()
    seen = {}

    class Watching(FakeTranscription):
        def finish(self, audio, **how):
            seen["working out the words"] = session.activity
            return super().finish(audio, **how)

    def record_until_silence(source, detector, heard=None, **kwargs):
        seen["recording"] = session.activity
        return np.zeros(480, np.float32)

    monkeypatch.setattr(session_module, "record_until_silence", record_until_silence)
    brain.stt = SimpleNamespace(listen=lambda: Watching("What time is it?"))
    session.conversation = ScriptedConversation(Reply())
    session._handle_interaction(AudioFeed(), timeline=FakeTimeline())

    assert seen == {"recording": "listening", "working out the words": "thinking"}


def test_a_session_started_before_the_save_uses_the_new_value(brain, connect, make_session, monkeypatch, tmp_path):
    # The silence setting is tuned by trying, so a save on the settings page reaches every
    # satellite already connected, at its next recording - not a copy kept from its start.
    brain.config = Config(path=str(tmp_path / "config.yaml"))
    sessions = [make_session(connect("bedroom")[0]), make_session(connect("kitchen", "kitchen-pi.local")[0])]
    durations = []

    def record_until_silence(source, detector, heard=None, **kwargs):
        durations.append(kwargs["silence_duration"])
        return np.zeros(480, np.float32)

    monkeypatch.setattr(session_module, "record_until_silence", record_until_silence)
    Brain.apply_settings(brain, {("thresholds", "silence_duration"): 1.2})
    for session in sessions:
        session.conversation = ScriptedConversation(Reply())
        session._handle_interaction(AudioFeed(), timeline=FakeTimeline())

    assert durations == [1.2, 1.2]


class QuietWordsTranscription(FakeTranscription):
    """As FakeTranscription, for the real Nemotron's listener, which can say how long its words have been still."""

    def quiet_words(self):
        return None


def _recordings(monkeypatch, ended_by="silence", speech=None, **report):
    """
    Replaces record_until_silence with a spy keeping what each recording was asked, and ending as given -
    with the user having spoken for this many seconds, if it says, and the rest of the report as given.
    """
    asked = []

    def record_until_silence(source, detector, heard=None, **kwargs):
        asked.append(kwargs)
        kwargs["report"].update(ended_by=ended_by, **report)
        if speech is not None:
            kwargs["timeline"].marks.update(speech_started=1200, speech_ended=1200 + round(speech * 1000))
        return np.zeros(480, np.float32)

    monkeypatch.setattr(session_module, "record_until_silence", record_until_silence)
    return asked


def _record(session, brain, listener, feed=None):
    brain.stt = SimpleNamespace(listen=lambda: listener)
    session.conversation = ScriptedConversation(Reply())
    timeline = FakeTimeline()
    session._handle_interaction(AudioFeed() if feed is None else feed, timeline=timeline)
    return timeline


def test_a_push_to_talk_satellite_gets_both_rules(brain, connect, make_session, monkeypatch):
    # The PC's microphone is close, so his voice is far louder than a game nearby and the
    # words stopping are a better sign he has finished than the quiet - see recording.py.
    asked = _recordings(monkeypatch)
    satellite, _ = connect(name="pc", hostname="pc.local")
    satellite.push_to_talk = True
    listener = QuietWordsTranscription("What time is it?")
    _record(make_session(satellite), brain, listener)

    (kwargs,) = asked
    assert kwargs["voice_drop"] == pytest.approx(0.126, abs=0.001)
    assert kwargs["words_quiet"] == listener.quiet_words
    assert kwargs["no_words_after"] == 1.5
    assert kwargs["report"] == {"ended_by": "silence"}


def test_a_saved_setting_is_used_by_the_next_recording(brain, connect, make_session, monkeypatch, tmp_path):
    brain.config = Config(path=str(tmp_path / "config.yaml"))
    asked = _recordings(monkeypatch)
    satellite, _ = connect(name="pc", hostname="pc.local")
    satellite.push_to_talk = True
    session = make_session(satellite)
    _record(session, brain, QuietWordsTranscription())
    Brain.apply_settings(brain, {("thresholds", "press_voice_drop_db"): 12,
                                 ("thresholds", "press_no_words_seconds"): 2.5})
    _record(session, brain, QuietWordsTranscription())

    # What config.yaml ships, then what was saved - neither a copy kept from the session's start.
    assert [kwargs["voice_drop"] for kwargs in asked] == [pytest.approx(0.126, abs=0.001),
                                                         pytest.approx(0.251, abs=0.001)]
    assert [kwargs["no_words_after"] for kwargs in asked] == [1.5, 2.5]


def test_a_wake_word_satellite_gets_neither_rule(brain, make_session, monkeypatch):
    asked = _recordings(monkeypatch)
    _record(make_session(), brain, QuietWordsTranscription("What time is it?"))

    (kwargs,) = asked
    assert kwargs["voice_drop"] is None
    assert kwargs["words_quiet"] is None


def test_a_listener_without_quiet_words_gets_only_the_voice_drop(brain, connect, make_session, monkeypatch):
    # A listener which can't say how long its words have been still, as the stand-ins
    # for it here can't - the recording then needs no word before the voice drop counts.
    asked = _recordings(monkeypatch)
    satellite, _ = connect(name="pc", hostname="pc.local")
    satellite.push_to_talk = True
    _record(make_session(satellite), brain, FakeTranscription("What time is it?"))

    (kwargs,) = asked
    assert kwargs["voice_drop"] == pytest.approx(0.126, abs=0.001)
    assert kwargs["words_quiet"] is None


def test_the_timeline_notes_what_ended_it(brain, connect, make_session, monkeypatch):
    # Whichever kind of satellite it was, so latency.jsonl can be read for what ended each recording.
    _recordings(monkeypatch, ended_by="voice drop")
    satellite, _ = connect(name="pc", hostname="pc.local")
    satellite.push_to_talk = True

    assert _record(make_session(satellite), brain, QuietWordsTranscription()).notes["ended_by"] == "voice drop"
    assert _record(make_session(), brain, QuietWordsTranscription()).notes["ended_by"] == "voice drop"


def test_a_recording_ended_on_a_press_is_noted_as_pressed(brain, connect, make_session, monkeypatch):
    # The recorder only knows the feed ended, but the satellite says whether that was his key.
    _recordings(monkeypatch, ended_by="feed ended")
    satellite, _ = connect(name="pc", hostname="pc.local")
    satellite.push_to_talk = True
    session = make_session(satellite)
    pressed, let_go = AudioFeed(), AudioFeed()
    pressed.end(pressed=True)
    let_go.end()

    assert _record(session, brain, QuietWordsTranscription(), feed=pressed).notes["ended_by"] == "pressed"
    # A feed which ended without a press - the satellite going, say - isn't one.
    assert _record(session, brain, QuietWordsTranscription(), feed=let_go).notes["ended_by"] == "feed ended"


def test_only_a_feed_ended_is_changed_to_pressed(brain, connect, make_session, monkeypatch):
    # A recording the quiet or the limit ended had finished before the press, whatever the feed did after.
    _recordings(monkeypatch, ended_by="silence")
    satellite, _ = connect(name="pc", hostname="pc.local")
    satellite.push_to_talk = True
    feed = AudioFeed()
    feed.end(pressed=True)

    assert _record(make_session(satellite), brain, QuietWordsTranscription(), feed=feed).notes["ended_by"] == "silence"


# A recording which ran to its limit, with the user still talking

def _cut_short(session, brain, reply, feed=None):
    """A request answered with the reply given. Returns what was said, and the recording's timeline."""
    brain.stt.texts.append("Write this down: the bins go out on")
    session.conversation = ScriptedConversation(reply)
    timeline = FakeTimeline()
    session._handle_interaction(AudioFeed() if feed is None else feed, timeline=timeline)
    return brain.tts.said, timeline


def test_a_request_cut_off_at_the_limit_is_said_to_have_been(brain, make_session, monkeypatch):
    # It was answered as if it were whole, with no word that only its start had been heard.
    _recordings(monkeypatch, ended_by="limit")
    said, _ = _cut_short(make_session(), brain, Reply(say="It's on Tuesday."))
    assert said == ["That was as long as I can listen for, so I only caught the start. It's on Tuesday."]
    assert session_module.CUT_SHORT == "That was as long as I can listen for, so I only caught the start."


def test_a_request_which_ended_on_the_quiet_isnt_said_to_have_been_cut_off(brain, make_session, monkeypatch):
    _recordings(monkeypatch, ended_by="silence")
    said, _ = _cut_short(make_session(), brain, Reply(say="It's on Tuesday."))
    assert said == ["It's on Tuesday."]


def test_a_request_the_satellite_cut_off_at_its_own_limit_is_said_to_have_been(brain, make_session, monkeypatch):
    # The satellite's limit comes a moment before the brain's, whose recorder then only knows the feed ended.
    _recordings(monkeypatch, ended_by="feed ended")
    session = make_session()
    limit, let_go = AudioFeed(), AudioFeed()
    limit.end(limit=True)
    let_go.end()

    said, timeline = _cut_short(session, brain, Reply(say="Okay."), feed=limit)
    assert said == [f"{session_module.CUT_SHORT} Okay."] and timeline.notes["ended_by"] == "limit"
    # A feed which only ended - the satellite going, say - wasn't cut off at a limit.
    said, timeline = _cut_short(session, brain, Reply(say="Okay."), feed=let_go)
    assert said[1:] == ["Okay."] and timeline.notes["ended_by"] == "feed ended"


def test_a_request_cut_off_which_is_answered_with_only_a_sound_is_still_said_to_have_been(brain, connect,
                                                                                         make_session, monkeypatch):
    _recordings(monkeypatch, ended_by="limit")
    satellite, pi = connect()
    said, _ = _cut_short(make_session(satellite), brain, Reply(sounds=[("success_chime.wav", "general")]))
    assert said == [session_module.CUT_SHORT]


def test_speech_from_whats_playing_cut_off_at_the_limit_is_still_said_nothing_to(brain, make_session, monkeypatch):
    _recordings(monkeypatch, ended_by="limit")
    said, _ = _cut_short(make_session(), brain, Reply(not_for_me=True))
    assert said == []


def test_a_note_dictated_in_a_request_cut_off_at_the_limit_says_so_itself(brain, connect, make_session,
                                                                           monkeypatch):
    # Saved cut short and confirmed as saved, the file was all that was left of it, and looked whole.
    _recordings(monkeypatch, ended_by="limit")
    session, asked = _at_the_pc(brain, connect, make_session)
    brain.stt.texts.append("Write this down: the bins go out on")

    class Noting(ScriptedConversation):
        def handle(self, text, follow_up=False, timeline=None, typed=False):
            return Reply(say=_note(session, "Bins", "The bins go out on").say)

    session.conversation = Noting()
    session._handle_interaction(AudioFeed(), timeline=FakeTimeline(), pressed=True)
    assert asked == [("Bins", "The bins go out on\n\n(Cut off here: that was as long as Nova can listen for.)")]
    assert session_module.NOTE_CUT_SHORT == "(Cut off here: that was as long as Nova can listen for.)"
    assert brain.tts.said == [f"{session_module.CUT_SHORT} Saved to your Downloads as Bins."]
    # Only a note of that request: the next, heard whole, is as it was dictated.
    assert _note(session, "Bins", "Green on Tuesday.").ok
    assert asked[1] == ("Bins", "Green on Tuesday.")


def test_a_note_as_long_as_a_note_may_be_is_still_saved_when_its_request_was_cut_off(brain, connect, make_session):
    # The mark was added before the length was checked, so a note within its length of the most was refused
    # as too long for having been cut short.
    session, asked = _at_the_pc(brain, connect, make_session)
    longest = "x" * notes.MOST_TEXT
    session._cut_short = True
    assert _note(session, text=longest).ok
    # With no room for the mark it's left off, as the satellite refuses a longer one: the note is what matters.
    assert len(asked) == 1 and len(asked[0][1]) == notes.MOST_TEXT
    # With room, it's there - and one too long as dictated is refused, as ever.
    assert _note(session, text="x" * 100).ok and asked[1][1].endswith(session_module.NOTE_CUT_SHORT)
    assert not _note(session, text=longest + "x").ok and len(asked) == 2


# The last 50 long recordings, kept for seeing whether the ends work - see long_recordings.py

def _long_recordings(tmp_path):
    path = tmp_path / "long-recordings.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_a_long_push_to_talk_recording_is_noted_with_its_words(brain, connect, make_session, monkeypatch, tmp_path):
    _recordings(monkeypatch, ended_by="no new words", speech=6.5, loudness=0.3, levels=[0.3, 0.2])
    monkeypatch.setattr(session_module, "transcripts_logged", lambda: True)
    satellite, _ = connect(name="pc", hostname="pc.local")
    satellite.push_to_talk = True
    before = datetime.now().replace(microsecond=0)
    _record(make_session(satellite), brain, QuietWordsTranscription("What time is it?"))

    (line,) = _long_recordings(tmp_path)
    # When it was heard, then the numbers the recorder saw and the words.
    assert before <= datetime.fromisoformat(line.pop("at")) <= datetime.now()
    assert line == {"speech_seconds": 6.5, "ended_by": "no new words", "loudness": 0.3, "levels": [0.3, 0.2],
                    "words": "What time is it?"}


def test_a_long_recording_is_noted_without_its_words_while_transcripts_are_off(brain, connect, make_session,
                                                                              monkeypatch, tmp_path):
    _recordings(monkeypatch, speech=6.5)
    monkeypatch.setattr(session_module, "transcripts_logged", lambda: False)
    satellite, _ = connect(name="pc", hostname="pc.local")
    satellite.push_to_talk = True
    _record(make_session(satellite), brain, QuietWordsTranscription("What time is it?"))

    (line,) = _long_recordings(tmp_path)
    assert line["speech_seconds"] == 6.5
    assert "words" not in line
    assert "What time is it?" not in (tmp_path / "long-recordings.jsonl").read_text()


def test_a_long_recording_with_no_words_heard_is_still_noted(brain, connect, make_session, monkeypatch, tmp_path):
    # Loud sound which wasn't speech is the case the notes are partly for.
    _recordings(monkeypatch, ended_by="limit", speech=9.0)
    monkeypatch.setattr(session_module, "transcripts_logged", lambda: True)
    satellite, _ = connect(name="pc", hostname="pc.local")
    satellite.push_to_talk = True
    _record(make_session(satellite), brain, QuietWordsTranscription("", imagined=True))

    (line,) = _long_recordings(tmp_path)
    assert line["ended_by"] == "limit" and line["words"] == ""


def test_a_long_recording_speech_to_text_failed_on_says_so(brain, connect, make_session, monkeypatch, tmp_path):
    # Otherwise it would look, in the note, like loud sound in which no word was heard.
    _recordings(monkeypatch, ended_by="limit", speech=9.0)
    monkeypatch.setattr(session_module, "transcripts_logged", lambda: True)
    satellite, _ = connect(name="pc", hostname="pc.local")
    satellite.push_to_talk = True
    failed = QuietWordsTranscription()
    failed.finish = lambda audio, **how: {"text": "", "error": "Failed to decode"}
    _record(make_session(satellite), brain, failed)

    (line,) = _long_recordings(tmp_path)
    assert line["stt_error"] is True and line["words"] == ""


def test_a_short_push_to_talk_recording_is_not_noted(brain, connect, make_session, monkeypatch, tmp_path):
    _recordings(monkeypatch, speech=4.0)
    satellite, _ = connect(name="pc", hostname="pc.local")
    satellite.push_to_talk = True
    _record(make_session(satellite), brain, QuietWordsTranscription("What time is it?"))

    assert _long_recordings(tmp_path) == []


def test_a_recording_with_no_speech_marks_is_not_noted(brain, connect, make_session, monkeypatch, tmp_path):
    # Speech which never started has no length to be long.
    _recordings(monkeypatch)
    satellite, _ = connect(name="pc", hostname="pc.local")
    satellite.push_to_talk = True
    _record(make_session(satellite), brain, QuietWordsTranscription("What time is it?"))

    assert _long_recordings(tmp_path) == []


def test_a_long_wake_word_recording_is_not_noted(brain, make_session, monkeypatch, tmp_path):
    # The Pi's recordings behave as they always have.
    _recordings(monkeypatch, speech=9.0)
    _record(make_session(), brain, QuietWordsTranscription("What time is it?"))

    assert _long_recordings(tmp_path) == []


def test_a_recording_ended_on_a_press_is_noted_as_pressed_in_the_long_ones(brain, connect, make_session,
                                                                         monkeypatch, tmp_path):
    _recordings(monkeypatch, ended_by="feed ended", speech=8.0)
    satellite, _ = connect(name="pc", hostname="pc.local")
    satellite.push_to_talk = True
    feed = AudioFeed()
    feed.end(pressed=True)
    _record(make_session(satellite), brain, QuietWordsTranscription("What time is it?"), feed=feed)

    (line,) = _long_recordings(tmp_path)
    assert line["ended_by"] == "pressed"


def test_a_note_which_cannot_be_kept_does_not_stop_the_reply(brain, connect, make_session, monkeypatch, tmp_path):
    _recordings(monkeypatch, speech=8.0)
    satellite, _ = connect(name="pc", hostname="pc.local")
    satellite.push_to_talk = True
    session = make_session(satellite)
    session.long_recordings_file = str(tmp_path / "missing" / "long-recordings.jsonl")
    _record(session, brain, QuietWordsTranscription("What time is it?"))

    assert session.conversation.heard == [("What time is it?", False)]


def _conversations(tmp_path):
    """Each day's conversations as they were kept, without their times."""
    return [line.split("  ", 1)[1] for file in sorted((tmp_path / "conversations").glob("*.txt"))
            for line in file.read_text(encoding="utf-8").splitlines()]


@pytest.mark.parametrize("kept", [True, False])
def test_what_is_said_both_ways_is_in_the_days_transcript_only_while_it_is_kept(brain, connect, make_session,
                                                                               monkeypatch, tmp_path, kept):
    monkeypatch.setattr(session_module, "transcripts_logged", lambda: kept)
    session = make_session()
    session.conversation = ScriptedConversation(Reply(say="I'll look into it."))
    session._reply_to("Is there a pitch free tonight?", False, FakeTimeline())
    # What's said by itself is there too: the helper's answer, a timer, a message from Home Assistant.
    session.announce("About the pitch: one is free at 8, for £60.", sound=None)

    assert _conversations(tmp_path) == ([
        "bedroom  You: Is there a pitch free tonight?", "bedroom  Nova: I'll look into it.",
        "bedroom  Nova: About the pitch: one is free at 8, for £60."] if kept else [])


# For a clock display - see docs/decisions/0013

def test_a_hold_starts_a_conversation_like_a_wake(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Okay."))
    brain.stt.texts = ["What time is it?"]
    pi.answers = [said(before=0)]
    heard = []
    session.watch(lambda: heard.append(session.heard))
    thread = running(session)

    assert session.listen_now()
    assert wait_for(lambda: pi.messages("allow"))
    assert len(pi.messages("listen")) == 1
    # Heard and answered as a fresh request, not as the answer to a question.
    assert session.conversation.heard == [("What time is it?", False)]
    assert session.heard == "What time is it?" and "What time is it?" in heard
    assert brain.tts.said == ["Okay."]

    # Over once its conversation is, so the next hold starts another without the first
    # being let go of - and letting go of that one ends only its own recording.
    assert wait_for(lambda: session._idle.is_set())
    assert session.listen_now()
    assert wait_for(lambda: len(pi.messages("listen")) == 2)
    session.stop_held()
    assert wait_for(lambda: len(pi.messages("stop_listening")) == 2)
    assert pi.messages("stop_listening")[1]["recording"] == pi.messages("listen")[1]["recording"]
    pi.go()
    thread.join(5)


def test_a_hold_taken_up_part_way_through_a_conversation_is_over_with_it(make_session):
    # Held just as a wake word started a conversation, the hold's wake waits in the queue
    # and is answered there as talked over - so it isn't what the conversation started
    # from. Kept open after it, every later hold would be refused until a lift which may
    # never come.
    session = make_session()
    session.conversation = ScriptedConversation()
    assert session.listen_now()
    held = session.satellite.wakes.get_nowait()
    after = [dict(held, talked_over=True), None]

    def handle(feed, timeline, pre_roll=None, pressed=False):
        # As the end of each recording does - see Session._handle_interaction.
        session.satellite.stop_listening(feed)
        return after.pop(0)

    session._handle_interaction = handle
    session._converse({"talked_over": False, "feed": AudioFeed()})
    assert after == []

    assert session.listen_now()


def test_a_hold_works_while_muted(connect, make_session):
    # Muting stops the wake word, not a finger held on the clock on purpose - "when nova
    # muted, the mic should still work".
    satellite, pi = connect()
    session = make_session(satellite)
    session.set_muted(True)

    assert session.listen_now()
    assert wait_for(lambda: pi.messages("listen"))
    assert not satellite.wakes.empty()


def test_no_second_hold_during_a_conversation(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    # A second hold before the first has been answered isn't another.
    assert session.listen_now()
    assert not session.listen_now()
    assert satellite.wakes.qsize() == 1
    session.stop_held()
    satellite.wakes.get_nowait()

    session.conversation = ScriptedConversation(Reply(say="Today, you've got..."))
    brain.stt.texts = ["What's on today?"]
    # The reply plays on, so the conversation is still going.
    pi.held = {1}
    thread = running(session)
    pi.wake(said())
    assert wait_for(lambda: pi.messages("play_stream"))

    assert not session.listen_now()
    # Letting go of a hold which never was does nothing to the conversation.
    session.stop_held()
    time.sleep(0.1)
    assert len(pi.messages("listen")) == 1 and satellite.wakes.empty()
    assert len(pi.messages("stop_listening")) == 2 and session.activity == "speaking"
    pi.go()
    thread.join(5)


def test_letting_go_ends_the_recording(connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    # Without a hold, letting go does nothing.
    session.stop_held()

    assert session.listen_now()
    feed = satellite.wakes.get_nowait()["feed"]
    session.stop_held()
    session.stop_held()
    assert wait_for(lambda: pi.messages("stop_listening"))
    time.sleep(0.1)
    # Only the once, for that recording - which ends what's recorded of it.
    assert len(pi.messages("stop_listening")) == 1
    assert pi.messages("stop_listening")[0]["recording"] == pi.messages("listen")[0]["recording"]
    assert len(feed.listen(0).read(RATE)) == 0


def test_a_hold_on_a_satellite_which_has_gone_is_refused(connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    pi.go()
    assert wait_for(lambda: not satellite.connected)

    assert not session.listen_now()
    assert satellite.wakes.empty()


def test_watchers_hear_a_mute_change(connect, make_session):
    satellite, _ = connect()
    session = make_session(satellite)
    seen = []
    session.watch(lambda: seen.append(session.muted))
    session.set_muted(True)
    session.set_muted(True)
    session.set_muted(False)
    # Told only of a change, after it's made - so a clock's muted mark comes and goes at once.
    assert seen == [True, False]


def test_watchers_hear_each_change(brain, connect, make_session, caplog):
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Okay."))
    brain.stt.texts = ["Turn the lights on."]
    seen = []

    def watcher():
        seen.append(session.activity)

    def broken():
        raise RuntimeError("The display has gone")

    session.watch(watcher)
    session.watch(broken)
    thread = running(session)
    pi.wake(said())
    assert wait_for(lambda: pi.messages("allow") and session._idle.is_set())

    # One which fails is logged, and the conversation carries on regardless.
    assert brain.tts.said == ["Okay."]
    assert "listening" in seen and seen[-1] == "idle"
    assert seen.index("listening") < len(seen) - 1
    assert any("The display has gone" in record.getMessage() for record in caplog.records)

    # Told only of a change, and not once it's stopped watching.
    told = len(seen)
    session.activity = "idle"
    assert len(seen) == told
    session.unwatch(watcher)
    session.unwatch(broken)
    session.activity = "thinking"
    assert len(seen) == told
    pi.go()
    thread.join(5)


# Asked by typing, in Home Assistant - see docs/decisions/0027

def _waiting_for_a_typed_answer(session):
    """Whether a typed question is left open for its answer, with its turn over - so nothing waits on it."""
    return session._typed_question is not None and session._idle.is_set() and session.activity == "idle"


def test_what_a_satellite_asks_nova_to_say_is_said_in_novas_voice_with_no_sound_first(brain, connect, make_session,
                                                                                         caplog):
    # A Mac refused the microphone played its press sound and then nothing: no word anywhere.
    satellite, pi = connect("mac", "mac.local")
    session = make_session(satellite)
    session.volume.set("general", 40)
    session.volume.set("alarm", 90)
    thread = running(session)
    with caplog.at_level(logging.WARNING):
        pi.say("say", what="mic_refused")
        assert wait_for(lambda: pi.messages("play_stream") and pi.messages("stream_end"))
        said = ("I'm not allowed to use the microphone yet. Allow Nova in System Settings, Privacy and Security, "
                "Microphone.")
        assert brain.tts.said == [said] and session_module.SATELLITE_SAYS["mic_refused"] == said
        # As something said by itself, at the voice's volume and not the alarms', and with no chime.
        (stream,) = pi.messages("play_stream")
        assert stream["kind"] == "announcement" and stream["volume"] == 0.4
        assert pi.messages("play_sound") == []
        assert wait_for(lambda: not session._saying)
        # A kind Nova has no words for says nothing, and is logged.
        pi.say("say", what="read_out_his_diary")
        assert wait_for(lambda: "has no words for" in caplog.text)
    assert brain.tts.said == [said]
    pi.go()
    thread.join(5)


def test_a_microphone_which_gave_nothing_is_said_with_what_to_check(brain, connect, make_session):
    # A press with no microphone to hear it: the listening sound, and then nothing.
    satellite, pi = connect("pc", "pc.local")
    session = make_session(satellite)
    thread = running(session)
    pi.say("say", what="mic_silent")
    assert wait_for(lambda: pi.messages("stream_end") and not session._saying)
    assert brain.tts.said == ["I'm getting no sound from the microphone. Check it's connected and switched on."]
    pi.go()
    thread.join(5)


def test_a_microphone_live_though_he_asked_for_a_mute_is_said_in_the_icons_own_words(brain, connect, make_session):
    # The one sentence the computer's icon and its menu show, with "I" before it.
    from voice_assistant.app_menu import REASONS

    satellite, pi = connect("pc", "pc.local")
    session = make_session(satellite)
    thread = running(session)
    pi.say("say", what="mic_live")
    assert wait_for(lambda: pi.messages("stream_end") and not session._saying)
    assert brain.tts.said == ["I can't mute the microphone that's just been connected, so it's live."]
    assert brain.tts.said == [f"I {REASONS['mic_live']}."]
    pi.go()
    thread.join(5)


def test_a_press_which_cant_be_heard_is_answered_with_why_and_nothing_is_listened_for(brain, connect, make_session,
                                                                                         caplog):
    # A press on a Mac refused the microphone does all a press does but record: the brain is
    # told it as a wake which says why, and Nova's reply to it is that sentence.
    satellite, pi = connect("mac", "mac.local", push_to_talk=True)
    session = make_session(satellite)
    session.conversation = ScriptedConversation()
    session.volume.set("general", 40)
    thread = running(session)
    with caplog.at_level(logging.WARNING):
        pi.say("wake", talked_over=False, pressed=True, pre_roll=0, recording="wake-1", unheard="mic_refused")
        pi.say("audio_end", reason="cancelled")
        assert wait_for(lambda: pi.messages("allow") and session._idle.is_set())
    # Said once, as the reply to the press: at the voice's volume, with no sound before or after
    # it, and never "I didn't catch that".
    assert brain.tts.said == [session_module.SATELLITE_SAYS["mic_refused"]]
    (stream,) = pi.messages("play_stream")
    assert stream["kind"] == "reply" and stream["volume"] == 0.4
    assert pi.messages("play_sound") == []
    # Nothing was listened for or sent to speech-to-text, and nothing is logged as a fault: a warning or worse,
    # as the session's start is an INFO line, which a root logger another test left at INFO lets in.
    assert brain.stt.made == [] and session.conversation.heard == []
    assert [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING and (
        record.name.startswith("voice_assistant.session") or record.name.startswith("voice_assistant.rec"))] == []
    # What was going off is quietened as the press arrives, before the words, and let back after them.
    kinds = [message["type"] for message, _ in pi.received]
    assert pi.messages("silence")[0]["kind"] == "announcement" and pi.messages("allow")[-1]["kind"] == "announcement"
    assert kinds.index("silence") < kinds.index("play_stream") < max(
        place for place, kind in enumerate(kinds) if kind == "allow")
    pi.go()
    thread.join(5)


def test_a_press_which_cant_be_heard_for_a_reason_the_brain_doesnt_know_ends_without_a_word(brain, connect,
                                                                                            make_session, caplog):
    # A newer satellite's reason: the press still does what a press does, and its turn ends quietly.
    satellite, pi = connect("mac", "mac.local", push_to_talk=True)
    session = make_session(satellite)
    thread = running(session)
    with caplog.at_level(logging.WARNING):
        pi.say("wake", talked_over=False, pressed=True, pre_roll=0, recording="wake-1", unheard="mic_on_fire")
        pi.say("audio_end", reason="cancelled")
        assert wait_for(lambda: pi.messages("allow") and session._idle.is_set())
    assert brain.tts.said == [] and pi.messages("play_sound") == [] and pi.messages("play_stream") == []
    assert [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING and (
        record.name.startswith("voice_assistant.session") or record.name.startswith("voice_assistant.rec"))] == []
    pi.go()
    thread.join(5)


def test_a_sentence_still_waiting_to_be_said_isnt_said_twice(brain, connect, make_session):
    # The shortcut held down presses many times a second, and each press asks.
    satellite, pi = connect("mac", "mac.local")
    session = make_session(satellite)
    thread = running(session)
    # Held up as it would be behind a turn or another announcement.
    with session._announcing:
        for _ in range(5):
            pi.say("say", what="mic_refused")
        pi.say("ping")
        assert wait_for(lambda: pi.messages("pong"))
        assert brain.tts.said == []
    assert wait_for(lambda: pi.messages("stream_end") and not session._saying)
    assert len(brain.tts.said) == 1
    # Once said, the next press is told again.
    pi.say("say", what="mic_refused")
    assert wait_for(lambda: len(brain.tts.said) == 2)
    pi.go()
    thread.join(5)


def test_a_typed_request_is_answered_without_the_microphone(brain, connect, make_session, caplog):
    caplog.set_level(logging.DEBUG)
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="It's ten o'clock."))
    seen = []
    session.watch(lambda: seen.append(session.activity))
    thread = running(session)

    session.ask("What time is it?")
    assert wait_for(lambda: pi.messages("allow") and session._idle.is_set())

    # Heard as speech is, after speech-to-text, and said out loud - with no listening
    # sound, and the satellite never asked to listen.
    assert session.conversation.heard == [("What time is it?", False)]
    assert session.heard == "What time is it?"
    assert brain.tts.said == ["It's ten o'clock."] and len(pi.messages("play_stream")) == 1
    assert pi.messages("listen") == [] and pi.messages("play_sound") == [] and brain.stt.made == []
    # Thinking from the start, as there's nothing to listen to.
    assert seen[0] == "thinking" and "listening" not in seen
    # What was typed is logged only as what's heard is, so the transcripts setting decides.
    typed = [record for record in caplog.records if "What time is it?" in record.getMessage()]
    assert all(getattr(record, "transcript", False) for record in typed)
    pi.go()
    thread.join(5)


class NewsLLM:
    """Stands in for Claude, giving the news to everything - so the real Conversation decides whether it's listened after."""

    def __init__(self, answer="Nvidia's boss has apologised."):
        self.asked = []
        self.answer = answer

    def forget_stale_history(self):
        pass

    def note(self, text):
        pass

    def process_query(self, text, **kwargs):
        self.asked.append(text)
        return {"response": self.answer, "actions": [], "success": True, "news": True}

    def record_reply(self, *args, **kwargs):
        pass

    def remember(self, *args, **kwargs):
        pass


def test_the_news_typed_opens_no_typed_answer_but_spoken_is_listened_after(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation.llm = NewsLLM()
    brain.stt.texts = ["Tell me the headlines.", "Thanks."]
    pi.answers = [said()]
    thread = running(session)

    # Typed: nothing is listened for, and no question stands for a typed answer.
    session.ask("Tell me the headlines.")
    assert wait_for(lambda: len(brain.tts.said) == 1 and session._idle.is_set())
    assert session._typed_question is None and session.conversation.follow_ups == 0
    assert pi.messages("listen") == []

    # Spoken: the satellite is asked to listen for more after each, and each counts.
    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 3 and session._idle.is_set())
    assert len(pi.messages("listen")) == 2
    assert session.conversation.follow_ups == 2
    pi.go()
    thread.join(5)


def test_a_sound_with_no_words_after_the_news_is_only_the_falling_sound(brain, connect, make_session):
    # A cough or the television, most likely, as nothing had been asked which the user would be answering.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation.llm = NewsLLM()
    brain.stt.texts = ["Tell me the headlines.", "", ""]
    pi.answers = [said()]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.stt.made) == 2 and session._idle.is_set())
    assert brain.tts.said == ["Nvidia's boss has apologised."]
    assert _sounds(pi) == ["listening.wav", "listening.wav", "not_heard.wav"]

    # Said after the wake word, it's for Nova, whatever came before it.
    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 2 and session._idle.is_set())
    assert brain.tts.said[1] == "I didn't catch that."


def test_a_sound_with_no_words_after_a_question_is_said_not_to_be_caught(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation.llm = NewsLLM(answer="Which Nvidia story?")
    brain.stt.texts = ["Tell me the headlines.", ""]
    pi.answers = [said()]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 2 and session._idle.is_set())
    assert brain.tts.said == ["Which Nvidia story?", "I didn't catch that."]


def _muted_as_its_reply_is_said(session, pi):
    """Asks for something at a satellite, and mutes it part way through the reply, which then finishes."""
    pi.held = {1}
    running(session)
    pi.wake(said())
    assert wait_for(lambda: pi.messages("play_stream"))
    session.set_muted(True)


def test_the_news_isnt_listened_after_at_a_satellite_muted_meanwhile(brain, connect, make_session):
    # Muted from the page as it was said, or by "mute the microphone and tell me the news", the microphone was
    # opened all the same, with the listening sound - though nothing had been asked which needs an answer.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation.llm = NewsLLM()
    brain.stt.texts = ["Tell me the headlines."]
    _muted_as_its_reply_is_said(session, pi)
    pi.say("played", id=pi.messages("play_stream")[0]["id"])

    assert wait_for(session._idle.is_set)
    assert pi.messages("listen") == [] and _sounds(pi) == ["listening.wav"]
    # Nor is anything typed later taken for the answer to it.
    assert not session._answer_open


def test_a_request_typed_as_the_news_is_said_at_a_muted_satellite_is_answered(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation.llm = NewsLLM()
    brain.stt.texts = ["Tell me the headlines."]
    _muted_as_its_reply_is_said(session, pi)
    session.ask("Anything on Nvidia?")
    pi.say("played", id=pi.messages("play_stream")[0]["id"])

    assert wait_for(lambda: len(brain.tts.said) == 2 and session._idle.is_set())
    assert session.conversation.llm.asked[1:] == ["Anything on Nvidia?"] and pi.messages("listen") == []


def test_the_news_is_listened_after_at_a_muted_computer(brain, connect, make_session):
    # One which listens on a press of its key does so whatever the mute, so what follows a press does too.
    satellite, pi = connect("mac", "mac.local", push_to_talk=True)
    session = make_session(satellite)
    session.conversation.llm = NewsLLM()
    brain.stt.texts = ["Tell me the headlines."]
    _muted_as_its_reply_is_said(session, pi)
    pi.say("played", id=pi.messages("play_stream")[0]["id"])
    assert wait_for(lambda: pi.messages("listen"))


def test_a_question_is_listened_after_at_a_satellite_muted_meanwhile(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Which room?", listen_again=True), Reply(say="Okay."))
    brain.stt.texts = ["Turn the lights on.", "The kitchen."]
    pi.answers = [said()]
    _muted_as_its_reply_is_said(session, pi)
    pi.say("played", id=pi.messages("play_stream")[0]["id"])

    assert wait_for(lambda: len(session.conversation.heard) == 2)
    assert session.conversation.heard[1] == ("The kitchen.", True)


def test_a_typed_request_is_cut_to_the_longest_and_a_blank_one_dropped(make_session):
    session = make_session()
    session.ask("   ")
    session.ask("")
    session.ask("  " + "a" * (session_module.ASK_MOST + 20) + "  ")
    assert session._typed.get_nowait()[0] == "a" * session_module.ASK_MOST
    assert session._typed.empty()


def test_a_typed_request_waits_for_the_turn_in_progress(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Today, you've got..."), Reply(say="Okay."))
    brain.stt.texts = ["What's on today?"]
    # The first reply plays on until the test lets it finish.
    pi.held = {1}
    thread = running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("play_stream"))
    session.ask("Next one.")
    time.sleep(3 * session_module.WAKE_CHECK)
    # Not answered over the reply, nor does it stop it.
    held = pi.messages("play_stream")[0]["id"]
    assert session.conversation.heard == [("What's on today?", False)]
    assert not any(message.get("id") == held for message in pi.messages("stop"))

    pi.say("played", id=held)
    assert wait_for(lambda: len(session.conversation.heard) == 2 and session._idle.is_set())
    assert session.conversation.heard == [("What's on today?", False), ("Next one.", False)]
    assert brain.tts.said == ["Today, you've got...", "Okay."]
    assert not any(message.get("id") == held for message in pi.messages("stop"))
    pi.go()
    thread.join(5)


def test_a_question_after_a_typed_request_takes_a_typed_answer(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Which room?", listen_again=True),
                                                Reply(say="The kitchen lights are on."))
    thread = running(session)

    session.ask("Turn the lights on.")
    assert wait_for(lambda: _waiting_for_a_typed_answer(session))
    session.ask("The kitchen.")
    assert wait_for(lambda: len(brain.tts.said) == 2 and session._idle.is_set())

    # The answer, in the same conversation, which isn't started again for it - so a typed
    # "yes" confirms - and the microphone stays shut throughout.
    assert session.conversation.heard == [("Turn the lights on.", False), ("The kitchen.", True)]
    assert session.conversation.started == [False]
    assert pi.messages("listen") == [] and pi.messages("play_sound") == []
    assert session._typed_question is None
    pi.go()
    thread.join(5)


def test_an_answer_typed_while_the_question_is_said_is_taken(brain, connect, make_session):
    # A long question - typed straight back before it has finished, the answer still counts.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="I've found three lights. Which room?", listen_again=True),
                                                Reply(say="The kitchen lights are on."))
    pi.held = {1}
    thread = running(session)

    session.ask("Turn the lights on.")
    assert wait_for(lambda: pi.messages("play_stream"))
    session.ask("The kitchen.")
    time.sleep(0.2)
    question = pi.messages("play_stream")[0]["id"]
    # The question isn't cut short for it.
    assert not any(message.get("id") == question for message in pi.messages("stop"))
    pi.say("played", id=question)

    assert wait_for(lambda: len(brain.tts.said) == 2 and session._idle.is_set())
    assert session.conversation.heard == [("Turn the lights on.", False), ("The kitchen.", True)]
    assert pi.messages("listen") == []
    pi.go()
    thread.join(5)


def test_a_typed_answer_ends_a_spoken_follow_up(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Which room?", listen_again=True),
                                                Reply(say="The kitchen lights are on."))
    # What speech-to-text would have made of the answer, had it been listened to the end.
    brain.stt.texts = ["Turn the lights on.", "The hall."]
    thread = running(session)

    pi.wake(said())
    # Nothing is said back, so the listen stays open until the typed answer ends it.
    assert wait_for(lambda: pi.messages("listen"))
    session.ask("The kitchen.")
    assert wait_for(lambda: len(brain.tts.said) == 2 and session._idle.is_set())

    assert session.conversation.heard == [("Turn the lights on.", False), ("The kitchen.", True)]
    # That listen was ended there and then, and its transcription let go of.
    recording = pi.messages("listen")[0]["recording"]
    assert any(message.get("recording") == recording for message in pi.messages("stop_listening"))
    assert brain.stt.made[1].cancelled and brain.stt.made[1].finished_with is None
    assert len(pi.messages("listen")) == 1
    pi.go()
    thread.join(5)


def test_typed_requests_work_while_muted(brain, connect, make_session):
    # Typing uses no microphone, so mute - "Nova doesn't listen" - doesn't stop it.
    satellite, pi = connect()
    session = make_session(satellite)
    session.set_muted(True)
    session.conversation = ScriptedConversation(Reply(say="It's ten o'clock."))
    thread = running(session)

    session.ask("What time is it?")
    assert wait_for(lambda: pi.messages("allow") and session._idle.is_set())
    assert session.conversation.heard == [("What time is it?", False)]
    assert brain.tts.said == ["It's ten o'clock."] and len(pi.messages("play_stream")) == 1
    assert pi.messages("listen") == [] and pi.messages("play_sound") == []
    assert session.muted
    pi.go()
    thread.join(5)


def test_no_typed_answer_ends_the_turn_quietly(brain, connect, make_session, monkeypatch):
    monkeypatch.setattr(session_module, "TYPED_ANSWER_WAIT", 0.2)
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Which room?", listen_again=True), Reply(say="Okay."))
    thread = running(session)

    session.ask("Turn the lights on.")
    # Left open, then given up on once its time is up.
    assert wait_for(lambda: session._typed_question is not None)
    assert wait_for(lambda: pi.messages("allow") and session._idle.is_set())
    assert wait_for(lambda: session._typed_question is None)
    assert session.conversation.heard == [("Turn the lights on.", False)]
    # Nothing more is said, nor any sound played, and nothing listened for.
    assert brain.tts.said == ["Which room?"]
    assert pi.messages("play_sound") == [] and pi.messages("listen") == []
    assert session.activity == "idle"

    # And something typed after it is a fresh request, in a conversation of its own.
    session.ask("Never mind.")
    assert wait_for(lambda: len(session.conversation.heard) == 2)
    assert session.conversation.heard[1] == ("Never mind.", False)
    assert session.conversation.started == [False, False]
    pi.go()
    thread.join(5)


def test_a_typed_answer_wait_ends_when_the_satellite_goes(brain, connect, make_session, caplog):
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Which room?", listen_again=True))
    thread = running(session)

    session.ask("Turn the lights on.")
    assert wait_for(lambda: _waiting_for_a_typed_answer(session))
    pi.go()
    thread.join(2)

    assert not thread.is_alive()
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []


def test_a_timer_rings_while_a_typed_answer_is_awaited(brain, connect, make_session):
    # Waiting in the turn, a timer went off up to a minute late while nobody typed.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Shut down the PC?", listen_again=True),
                                                Reply(say="Shutting it down."))
    thread = running(session)

    session.ask("Shut down my PC.")
    assert wait_for(lambda: _waiting_for_a_typed_answer(session))
    rang = []
    ringing = threading.Thread(target=lambda: rang.append(session.announce("Your timer's done.", ringing=True)),
                               daemon=True)
    ringing.start()
    ringing.join(3)
    assert rang == [True] and "Your timer's done." in brain.tts.said

    # The answer still counts, in the conversation which asked.
    session.ask("Yes.")
    assert wait_for(lambda: len(session.conversation.heard) == 2 and session._idle.is_set())
    assert session.conversation.heard == [("Shut down my PC.", False), ("Yes.", True)]
    assert session.conversation.started == [False]
    assert brain.tts.said[-1] == "Shutting it down."
    pi.go()
    thread.join(5)


def test_a_wake_word_clears_a_typed_question(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Which room?", listen_again=True), Reply(say="Okay."),
                                                Reply(say="Sorry?"))
    brain.stt.texts = ["Stop."]
    thread = running(session)

    session.ask("Turn the lights on.")
    assert wait_for(lambda: _waiting_for_a_typed_answer(session))
    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 2 and session._idle.is_set())
    assert session.conversation.heard == [("Turn the lights on.", False), ("Stop.", False)]
    assert session._typed_question is None

    # So what's typed next is a fresh request, not that question's answer.
    session.ask("The kitchen.")
    assert wait_for(lambda: len(brain.tts.said) == 3 and session._idle.is_set())
    assert session.conversation.heard[2] == ("The kitchen.", False)
    assert session.conversation.started == [False, False, False]
    pi.go()
    thread.join(5)


def test_a_routine_clears_a_typed_question(brain, make_session):
    # Its conversation of its own drops what a yes to the question would have done.
    session = make_session()
    session.music = SimpleNamespace(hold=lambda: None, release=lambda after=0: None)
    session.conversation = SimpleNamespace(start=lambda: None, run_routine=lambda routine: Reply())
    session._typed_question = (time.monotonic(), time.monotonic() + 60)

    session.run_routine({"name": "Good morning", "steps": ["what's the weather"]})
    assert session._typed_question is None


def test_a_routine_does_what_is_left_until_after_it_is_said(brain, make_session):
    # A routine's "lock my PC" at a PC is pressed once the routine's words are said, or when it says nothing.
    session = make_session()
    order = []
    session.music = SimpleNamespace(hold=lambda: None, release=lambda after=0: None)
    session._play_announcement = lambda playback, still_wanted=None: order.append("said")
    session.speaker = SimpleNamespace(play_stream=lambda *args, **kwargs: None, close=lambda: None)
    brain.tts = SimpleNamespace(stream=lambda message: None, sample_rate=22050)
    after = [lambda: order.append("press") or {"success": True}]
    session.conversation = SimpleNamespace(start=lambda: None, run_routine=lambda routine: Reply(say="Night.", after=after))
    session.run_routine({"name": "Night", "steps": ["lock my pc"]})
    session.conversation.run_routine = lambda routine: Reply(after=after)
    session.run_routine({"name": "Night", "steps": ["lock my pc"]})
    assert order == ["said", "press", "press"]


def test_an_answer_typed_before_its_question_is_talked_over_is_answered_after(brain, connect, make_session):
    # Kept as a fresh request rather than lost, once the wake word said over the question is answered.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="I've found three lights. Which room?", listen_again=True),
                                                Reply(say="Okay."), Reply(say="Sorry?"))
    brain.stt.texts = ["Stop."]
    pi.held = {1}
    thread = running(session)

    session.ask("Turn the lights on.")
    assert wait_for(lambda: pi.messages("play_stream"))
    session.ask("The kitchen.")
    assert wait_for(lambda: session._typed_answer == "The kitchen.")
    pi.wake(said(), talked_over=True)
    assert wait_for(lambda: len(session.conversation.heard) == 3 and session._idle.is_set())

    assert session.conversation.heard == [("Turn the lights on.", False), ("Stop.", False), ("The kitchen.", False)]
    assert session.conversation.started == [False, True, False]
    pi.go()
    thread.join(5)


def test_something_typed_before_a_typed_question_isnt_its_answer(brain, connect, make_session):
    # Typed while the first request was still being worked out, before Nova knew it would ask.
    satellite, pi = connect()
    session = make_session(satellite)
    working, let_go = threading.Event(), threading.Event()

    class Slow(ScriptedConversation):
        def handle(self, text, follow_up=False, timeline=None, typed=False):
            if not self.heard:
                working.set()
                let_go.wait(5)
            return super().handle(text, follow_up=follow_up, timeline=timeline)

    session.conversation = Slow(Reply(say="Which room?", listen_again=True), Reply(say="Okay."))
    thread = running(session)

    session.ask("Turn the lights on.")
    assert working.wait(5)
    session.ask("What time is it?")
    let_go.set()
    assert wait_for(lambda: len(session.conversation.heard) == 2 and session._idle.is_set())

    # A fresh request, which drops the question.
    assert session.conversation.heard == [("Turn the lights on.", False), ("What time is it?", False)]
    assert session.conversation.started == [False, False]
    assert session._typed_question is None
    pi.go()
    thread.join(5)


def test_a_typed_request_waits_for_an_announcement_being_said(brain, connect, make_session):
    # Answered over it, it silenced a Speak, an alert or a routine part way - which then
    # counted as said, so a battery warning, sent again until it is, was lost.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="It's ten o'clock."))
    pi.held = {1}
    thread = running(session)
    said_out_loud = []
    announcing = threading.Thread(target=lambda: said_out_loud.append(session.announce("The washing's done.")),
                                  daemon=True)
    announcing.start()
    assert wait_for(lambda: pi.messages("play_stream"))

    session.ask("What time is it?")
    time.sleep(3 * session_module.WAKE_CHECK)
    assert pi.messages("silence") == [] and session.conversation.heard == []

    pi.say("played", id=pi.messages("play_stream")[0]["id"])
    announcing.join(3)
    assert said_out_loud == [True]
    assert wait_for(lambda: session.conversation.heard == [("What time is it?", False)] and session._idle.is_set())
    assert brain.tts.said == ["The washing's done.", "It's ten o'clock."]
    pi.go()
    thread.join(5)


def test_a_typed_turn_which_goes_wrong_is_skipped_and_the_session_carries_on(brain, connect, make_session,
                                                                             monkeypatch):
    # It reads the settings - for a start of the Conversation switch - and a failure there mustn't close the
    # session while its satellite stays connected.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Okay."))
    brain.stt.texts = ["What time is it?"]
    broken = [True]
    typed_turn = session._typed_turn

    def failing():
        if broken[0]:
            broken[0] = False
            raise RuntimeError("the settings couldn't be read")
        return typed_turn()

    monkeypatch.setattr(session, "_typed_turn", failing)
    thread = running(session)
    assert wait_for(lambda: not broken[0])
    time.sleep(0.2)
    assert thread.is_alive() and not session._closed.is_set()
    pi.wake(said())
    assert wait_for(lambda: brain.tts.said == ["Okay."], seconds=TURNS)


def test_only_a_wake_word_satellite_gets_playlist_tiles(make_session, connect):
    assert make_session()._device_controls().playlist_tiles is True
    satellite, _ = connect(name="pc", hostname="pc.local")
    satellite.push_to_talk = True
    assert make_session(satellite)._device_controls().playlist_tiles is False


def test_the_device_is_given_ask(make_session):
    session = make_session()
    assert session._device_controls().ask == session.ask


# The satellite's device in Home Assistant

def test_home_assistant_sees_and_changes_nova_as_the_settings_page_does(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    changed, played_at = [], []

    class Spotify:
        # Read every second, so Spotify's servers are never asked - Nova's own note of
        # the music's volume is used instead, as on the settings page.
        needs_internet = True

        def get_volume(self):
            raise AssertionError("Spotify was asked for its volume")

        def set_volume(self, percent):
            played_at.append(percent)
            return {"success": True, "message": "Done."}

        def close(self):
            pass

    levels = {"general": 60, "alarm": 80, "music": 40}
    session.volume = SimpleNamespace(
        CATEGORIES=("general", "alarm", "music"), percent=levels.get, get=lambda category: levels[category] / 100,
        set=lambda category, percent: changed.append((category, percent)) or {"success": True})
    session.music_player = Spotify()
    controls = session._device_controls()

    session.activity = "thinking"
    assert controls.status() == "thinking"
    assert controls.volumes() == {"general": 60, "alarm": 80, "music": 40}
    # The music's volume through the player, as the settings page changes it - and
    # Nova's note of Spotify's follows, so Home Assistant's slider doesn't spring back.
    controls.set_volume("music", 30)
    controls.set_volume("alarm", 90)
    assert played_at == [30] and changed == [("music", 30), ("alarm", 90)]

    # Whether the brain's speech-to-text is loaded.
    assert controls.backend() is True
    brain.stt = SimpleNamespace(loaded=False)
    assert controls.backend() is False

    controls.set_muted(True)
    assert session.muted and controls.muted()
    # Restart restarts the satellite.
    controls.restart()
    assert wait_for(lambda: pi.messages("restart"))


def test_home_assistant_sees_only_the_satellites_own_timers_and_alarms(brain, connect, make_session):
    # Each satellite's clock sensors showed every satellite's.
    in_bedroom = make_session(connect("bedroom", "bedroom-pi")[0])
    in_kitchen = make_session(connect("kitchen", "kitchen-pi")[0])
    brain.clock.set_timer(600, satellite="bedroom")
    brain.clock.set_timer(1200, label="pizza", satellite="kitchen")
    brain.clock.set_alarm(7, 0, satellite="kitchen")

    bedroom, kitchen = in_bedroom._device_controls().clock(), in_kitchen._device_controls().clock()
    assert [timer["name"] for timer in bedroom["timers"]] == ["10 minute timer"] and bedroom["alarms"] == []
    assert [timer["name"] for timer in kitchen["timers"]] == ["pizza reminder"] and len(kitchen["alarms"]) == 1


def test_speak_is_said_in_turn_even_when_muted(make_session):
    # Mute only stops Nova hearing "Hey Nova", so an automation's "the washing's done"
    # is still said. It's handed off at once, so a Stop pressed in Home Assistant
    # meanwhile isn't kept waiting behind it.
    let_go, said_out_loud = threading.Event(), []

    def announce(message):
        let_go.wait(2)
        said_out_loud.append(message)

    session = make_session()
    session.set_muted(True)
    session.announce = announce
    session._device_controls().speak("The washing's done")
    assert said_out_loud == []

    let_go.set()
    assert wait_for(lambda: said_out_loud, seconds=2)
    assert said_out_loud == ["The washing's done"]


@pytest.mark.parametrize("typed, seconds", [
    ("10", 600), ("1:20", 4800), ("1h 20m", 4800), ("1h 20", 4800), ("1 hour 20 minutes", 4800),
    ("90 min", 5400), ("30s", 30), ("2 hours", 7200), ("1 hour and 5 minutes", 3900),
    ("1h", 3600), ("45", 2700), ("20 mins", 1200), ("10m30s", 630), ("1H 20M", 4800), (" 1h 20m ", 4800),
    ("", None), ("0", None), ("soon", None), ("25 hours", None), ("10 bananas", None), ("20 5", None),
    ("1:60", None), ("1:99", None)])
def test_a_length_of_time_typed_for_a_timer(typed, seconds):
    assert session_module.timer_seconds(typed) == seconds


@pytest.mark.parametrize("typed, time", [
    ("07:00", (7, 0)), ("7:00", (7, 0)), ("07:00:00", (7, 0)), ("19:45", (19, 45)), ("7.30", (7, 30)),
    ("7am", (7, 0)), ("7 am", (7, 0)), ("7AM", (7, 0)), ("7.30pm", (19, 30)), ("7:30 p.m.", (19, 30)),
    ("12am", (0, 0)), ("12pm", (12, 0)), ("12.15am", (0, 15)), (" 6pm ", (18, 0)),
    ("7", None), ("7:5", None), ("25:00", None), ("7.60", None), ("13pm", None), ("0am", None), ("19:00pm", None),
    ("seven", None), ("", None)])
def test_a_time_typed_for_an_alarm(typed, time):
    assert session_module.alarm_time(typed) == time


def test_a_timer_or_alarm_from_home_assistant_which_isnt_set_says_why_to_its_box(make_session, brain):
    set_up = []
    brain.clock = SimpleNamespace(
        set_timer=lambda duration_seconds=None, satellite=None: set_up.append(("timer", duration_seconds))
        or {"success": duration_seconds != 600, "message": "You already have a timer for that."},
        set_alarm=lambda hour, minute, repeat=None, satellite=None: set_up.append(("alarm", hour, minute))
        or {"success": hour != 8, "message": "You already have a 8 AM alarm."},
        overview=lambda satellite=None: {})
    controls = make_session()._device_controls()
    assert [controls.add_timer(typed) for typed in ("1h 20", "whenever", "10")] == [None, "unread", "refused"]
    assert [controls.add_alarm(typed) for typed in ("7am", "7.30", "half seven", "08:00")] == [
        None, None, "unread", "refused"]
    assert set_up == [("timer", 4800), ("timer", 600), ("alarm", 7, 0), ("alarm", 7, 30), ("alarm", 8, 0)]


def test_timers_and_alarms_from_home_assistant_are_set_silently(make_session, brain, caplog):
    set_up = []
    brain.clock = SimpleNamespace(
        set_timer=lambda duration_seconds=None, satellite=None: set_up.append(("timer", duration_seconds, satellite))
        or {"success": True},
        set_alarm=lambda hour, minute, repeat=None, satellite=None: set_up.append(("alarm", hour, minute, repeat, satellite))
        or {"success": hour != 8, "message": "There's already an alarm at 8 AM."},
        overview=lambda satellite=None: {})
    session = make_session()
    said = []
    session.announce = lambda *args, **kwargs: said.append(args)
    controls = session._device_controls()
    controls.add_timer("1h 20")
    controls.add_alarm("07:05")
    controls.add_alarm("7:5")
    controls.add_alarm("25:00")
    controls.add_timer("whenever")
    with caplog.at_level(logging.WARNING):
        controls.add_alarm("08:00")
    name = session.satellite.name
    assert set_up == [("timer", 4800, name), ("alarm", 7, 5, None, name), ("alarm", 8, 0, None, name)]
    assert said == []
    # One the clock refused is logged with why.
    assert any("already an alarm" in record.getMessage() for record in caplog.records)


def test_say_on_nova_is_said_in_turn_without_a_sound(make_session):
    # Typed on the Nova view to be said out loud, so no chime first: the person typing
    # knows it's coming. Speak, which automations use, keeps its sound.
    let_go, said_out_loud = threading.Event(), []

    def announce(message, sound="announcement_sound.wav"):
        let_go.wait(2)
        said_out_loud.append((message, sound))

    session = make_session()
    session.set_muted(True)
    session.announce = announce
    session._device_controls().say("Dinner's ready")
    assert said_out_loud == []

    let_go.set()
    assert wait_for(lambda: said_out_loud, seconds=2)
    assert said_out_loud == [("Dinner's ready", None)]


def test_stop_silences_what_rings_and_what_nova_is_saying(brain, make_session):
    session = make_session()
    happened, ringing = [], [True]
    brain.clock = SimpleNamespace(is_ringing=lambda satellite=None: ringing[0],
                                  dismiss=lambda satellite=None: happened.append(("dismissed", satellite))
                                  or {"success": True, "message": "Okay."})
    session.speaker = SimpleNamespace(stop=lambda kinds: happened.append(("stopped", list(kinds))), close=lambda: None)
    controls = session._device_controls()

    controls.stop()
    # Only what rings on this satellite.
    assert happened == [("dismissed", "bedroom"), ("stopped", ["reply", "announcement"])]

    # With nothing ringing, there's nothing to dismiss.
    ringing[0] = False
    happened.clear()
    controls.stop()
    assert happened == [("stopped", ["reply", "announcement"])]


def test_home_assistants_stop_is_the_same_code(make_session):
    # The settings page's Stop goes through stop_what_rings_and_speaks too, so the two
    # can never drift apart.
    session = make_session()
    assert session._device_controls().stop == session.stop_what_rings_and_speaks


class StubPlayer:
    """Stands in for a music player: says what it is playing, and has the one cover and the playlists given."""

    def __init__(self, playing=None):
        self.playing = playing
        self.closed = False

    def now_playing(self):
        return self.playing

    def cover(self):
        return b"jpeg", "image/jpeg"

    def playlists(self):
        return ["Gym", "Evening"]

    def close(self):
        self.closed = True


class RecordingActions:
    """Stands in for the session's actions, keeping what Home Assistant had them do."""

    def __init__(self):
        self.calls = []

    def playback_here(self, action=None):
        self.calls.append(("playback_here", action))
        return {"success": True, "message": "Okay."}

    def play_without_offer(self, query=None, search_type=None):
        self.calls.append(("play_without_offer", query))
        return {"success": True, "message": "Playing."}

    def play_playlist(self, name=""):
        self.calls.append(("play_playlist", name))
        return {"success": True, "message": "Playing."}


@pytest.fixture
def with_music(brain, monkeypatch, make_session):
    """Makes a session with a stub player saying what it is playing, and actions that keep what they were asked."""
    def make(playing=None):
        player = StubPlayer(playing)
        monkeypatch.setattr(session_module, "make_player", lambda config, speaker, volume, spotify_speaker=None, **kwargs: player)
        session = make_session()
        session.actions = RecordingActions()
        return session, player

    return make


def test_without_a_player_the_device_has_no_music(make_session):
    controls = make_session()._device_controls()
    assert controls.now_playing is None and controls.cover is None and controls.playlists is None
    assert controls.playback is None and controls.play_playlist is None


def test_with_a_player_the_device_reads_the_music_from_it(with_music):
    session, player = with_music({"playing": True, "title": "Song", "artist": "Band"})
    controls = session._device_controls()
    assert controls.now_playing() == {"playing": True, "title": "Song", "artist": "Band"}
    assert controls.cover() == (b"jpeg", "image/jpeg")
    assert controls.playlists() == ["Gym", "Evening"]


def test_play_pause_pauses_what_plays_and_plays_what_does_not(with_music):
    session, player = with_music({"playing": True})
    controls = session._device_controls()
    controls.playback("play_pause")
    assert session.actions.calls == [("playback_here", "pause")]

    # Paused, or nothing playing at all, it plays - as "play some music" does.
    for playing in ({"playing": False}, None):
        player.playing = playing
        session.actions.calls.clear()
        controls.playback("play_pause")
        assert session.actions.calls == [("play_without_offer", None)]


def test_next_and_previous_go_through_the_spoken_actions(with_music):
    session, _ = with_music({"playing": True})
    controls = session._device_controls()
    controls.playback("next")
    controls.playback("previous")
    assert session.actions.calls == [("playback_here", "skip"), ("playback_here", "previous")]


def test_something_else_from_home_assistant_does_nothing(with_music):
    session, _ = with_music({"playing": True})
    session._device_controls().playback("rewind")
    assert session.actions.calls == []


def test_a_playlist_from_home_assistant_plays_through_the_actions(with_music):
    session, _ = with_music()
    session._device_controls().play_playlist("Gym")
    assert session.actions.calls == [("play_playlist", "Gym")]


def test_what_home_assistant_does_to_the_music_is_logged_without_what_plays(with_music, caplog):
    session, _ = with_music({"playing": True, "title": "Secret Song"})
    controls = session._device_controls()
    with caplog.at_level(logging.INFO):
        controls.playback("play_pause")
        controls.playback("next")
        controls.playback("previous")
        controls.play_playlist("Private Gym")
    logged = " ".join(record.getMessage() for record in caplog.records)
    assert "Play/pause from Home Assistant" in logged
    assert "Next from Home Assistant" in logged and "Previous from Home Assistant" in logged
    assert "Secret Song" not in logged and "Private Gym" not in logged


# Windows' media controls - see docs/decisions/0031

class ButtonPlayer(StubPlayer):
    """A stub player which also keeps what the buttons of Windows' media controls had it do."""

    def __init__(self, playing=None):
        super().__init__(playing)
        self.done = []

    def pause(self):
        self.done.append("pause")
        if self.playing:
            self.playing = dict(self.playing, playing=False)
        return {"success": True, "message": "Paused"}

    def cancel_resume(self):
        self.done.append("cancel_resume")

    def skip(self):
        self.done.append("skip")
        return {"success": True, "message": "Skipped"}

    def previous(self):
        self.done.append("previous")
        return {"success": True, "message": "Previous track"}

    def was_playing(self):
        return False


@pytest.fixture
def with_media_controls(brain, connect, monkeypatch, make_session):
    """
    Makes a running session for a satellite with Windows' media controls - or without, if
    asked - with a player saying what it plays, and actions which keep what they're asked.
    """
    monkeypatch.setattr(session_module, "MEDIA_EVERY", 0.05)

    def make(playing=None, media_controls=True, player=True, name="pc"):
        made = ButtonPlayer(playing) if player else None
        monkeypatch.setattr(session_module, "make_player",
                            lambda config, speaker, volume, spotify_speaker=None, **kwargs: made)
        satellite, pi = connect(name, f"{name}.local", media_controls=media_controls)
        session = make_session(satellite)
        session.actions = RecordingActions()
        running(session)
        return session, made, pi

    return make


def now_playing(pi):
    return [(message, payload) for message, payload in pi.received if message["type"] == "now_playing"]


SONG = {"track": "Song", "artist": "Band", "album": "Album", "playing": True, "position": 3.0,
        "duration": 200, "cover": "al-1"}


def test_a_satellite_with_media_controls_is_told_what_its_music_is_doing(with_media_controls):
    session, player, pi = with_media_controls(dict(SONG))
    assert wait_for(lambda: now_playing(pi))
    assert now_playing(pi) == [({"type": "now_playing", "state": "playing", "track": "Song", "artist": "Band",
                                 "album": "Album", "cover": True, "bytes": 4}, b"jpeg")]
    # Read again and again, but sent only when it changes - and the cover only with a new one.
    time.sleep(0.3)
    assert len(now_playing(pi)) == 1
    player.playing = dict(SONG, playing=False, position=4.0)
    assert wait_for(lambda: len(now_playing(pi)) == 2)
    assert now_playing(pi)[1] == ({"type": "now_playing", "state": "paused", "track": "Song", "artist": "Band",
                                   "album": "Album"}, b"")
    player.playing = None
    assert wait_for(lambda: len(now_playing(pi)) == 3)
    assert now_playing(pi)[2][0] == {"type": "now_playing", "state": "stopped", "track": "", "artist": "",
                                     "album": ""}


def test_spotify_playing_elsewhere_is_stopped_on_the_satellite(with_media_controls):
    session, player, pi = with_media_controls(dict(SONG, here=False))
    assert wait_for(lambda: now_playing(pi))
    assert now_playing(pi)[0][0]["state"] == "stopped"


def test_a_satellite_without_media_controls_is_never_told(with_media_controls):
    session, player, pi = with_media_controls(dict(SONG), media_controls=False)
    pi.say("media", action="pause")
    time.sleep(0.3)
    assert now_playing(pi) == []
    assert player.done == []


def test_without_music_a_satellite_with_media_controls_is_never_told(with_media_controls):
    session, player, pi = with_media_controls(media_controls=True, player=False)
    time.sleep(0.3)
    assert now_playing(pi) == []


def test_pause_from_windows_pauses_this_satellites_own_music_and_keeps_it_paused(with_media_controls):
    session, player, pi = with_media_controls(dict(SONG))
    assert wait_for(lambda: now_playing(pi))
    pi.say("media", action="pause")
    assert wait_for(lambda: len(now_playing(pi)) == 2)
    # Paused here, and not brought back once Nova finishes talking.
    assert player.done == ["pause", "cancel_resume"]
    assert now_playing(pi)[1][0]["state"] == "paused"
    # Never through the actions, which pause the whole room.
    assert session.actions.calls == []


def test_what_he_asks_of_the_music_is_told_to_the_brain_for_a_move_on_its_way(brain, with_media_controls, make_session,
                                                                              monkeypatch):
    # It calls off a move to the phone.
    asked = []
    brain.music_asked_for = lambda satellite, pause=False: asked.append((satellite, pause))
    session, player, pi = with_media_controls(dict(SONG))
    pi.say("media", action="pause")
    assert wait_for(lambda: asked == [(session.satellite.name, True)])
    executor = make_session().actions
    executor.music = SimpleNamespace(play=lambda query, search_type=None: {"success": True, "message": "Playing"},
                                     pause=lambda: {"success": True, "message": "Paused"}, cancel_resume=lambda: None,
                                     was_playing=lambda: False, needs_internet=False)
    asked.clear()
    executor.control_playback("pause")
    executor.play_without_offer("Example")
    assert asked == [("bedroom", True), ("bedroom", False)]


def test_a_pause_from_windows_which_fails_still_keeps_the_music_from_coming_back(with_media_controls):
    # Spotify's pause can fail, say, while the music is paused for Nova talking: the
    # user still asked for it paused, so it isn't brought back once Nova finishes.
    session, player, pi = with_media_controls(dict(SONG))
    player.pause = lambda: player.done.append("pause") or {"success": False, "message": "No"}
    assert wait_for(lambda: now_playing(pi))
    pi.say("media", action="pause")
    assert wait_for(lambda: len(now_playing(pi)) == 2)
    assert player.done == ["pause", "cancel_resume"]


@pytest.mark.parametrize("action, done", [("next", ["skip"]), ("previous", ["previous"])])
def test_next_and_previous_from_windows_skip_this_satellites_own_music(with_media_controls, action, done):
    session, player, pi = with_media_controls(dict(SONG))
    assert wait_for(lambda: now_playing(pi))
    pi.say("media", action=action)
    # Sent again at once, even unchanged, so the satellite shows what the brain made of it.
    assert wait_for(lambda: len(now_playing(pi)) == 2)
    assert player.done == done
    assert session.actions.calls == []


@pytest.mark.parametrize("playing", [dict(SONG, playing=False), None], ids=["paused", "nothing"])
def test_play_from_windows_plays_as_home_assistants_play_does(with_media_controls, playing):
    # Carries on what's paused here, or with nothing loaded plays as "play some music" does.
    session, player, pi = with_media_controls(playing)
    assert wait_for(lambda: now_playing(pi))
    pi.say("media", action="play")
    assert wait_for(lambda: len(now_playing(pi)) == 2)
    assert session.actions.calls == [("play_without_offer", None)]
    assert player.done == []


def test_pause_from_windows_leaves_the_rest_of_the_room_playing(brain, with_media_controls):
    pc, pc_player, pi = with_media_controls(dict(SONG))
    other, other_player, _ = with_media_controls(dict(SONG), media_controls=False, name="bedroom")
    brain.room_sessions = lambda name: [pc, other]
    assert wait_for(lambda: now_playing(pi))
    pi.say("media", action="pause")
    assert wait_for(lambda: len(now_playing(pi)) == 2)
    assert pc_player.done == ["pause", "cancel_resume"]
    assert other_player.done == []


def test_what_windows_does_to_the_music_is_logged_without_what_plays(with_media_controls, caplog):
    session, player, pi = with_media_controls(dict(SONG, track="Secret Song"))
    assert wait_for(lambda: now_playing(pi))
    with caplog.at_level(logging.INFO):
        for action in ("pause", "play", "next", "previous"):
            pi.say("media", action=action)
        assert wait_for(lambda: len(now_playing(pi)) == 5)
    logged = " ".join(record.getMessage() for record in caplog.records)
    for said in ("Pause from Windows", "Play from Windows", "Next from Windows", "Previous from Windows"):
        assert said in logged
    assert "Secret Song" not in logged


def test_a_player_which_fails_is_logged_once_and_tried_again(with_media_controls, caplog):
    session, player, pi = with_media_controls(dict(SONG))
    failing = [True]

    def now():
        if failing[0]:
            raise RuntimeError("Navidrome went away")
        return dict(SONG, track="Back")

    with caplog.at_level(logging.ERROR):
        player.now_playing = now
        time.sleep(0.3)
        failing[0] = False
        assert wait_for(lambda: [message for message, _ in now_playing(pi) if message["track"] == "Back"])
    assert len([record for record in caplog.records if "Navidrome went away" in record.getMessage()]) == 1


def test_stop_never_deletes_a_repeating_alarm(brain, make_session):
    # A daily alarm stopped as it rings has only this morning's silenced - it rings
    # again the next day, as saying "stop" leaves it.
    session = make_session()
    clock = brain.clock
    clock.alarm_ring_duration = 0
    clock.set_alarm(7, 0, "daily", satellite="bedroom")
    [alarm] = clock._alarms.values()
    # The 7am before the next one, which has just come due.
    ringing = datetime.fromtimestamp(alarm["due_at"]) - timedelta(days=1)
    alarm["due_at"] = ringing.timestamp()
    clock._tick(time.time())
    assert clock.is_ringing(satellite="bedroom")

    session.stop_what_rings_and_speaks()

    assert not clock.is_ringing()
    [kept] = clock.overview()["alarms"]
    assert kept["id"] == alarm["id"]
    assert datetime.fromtimestamp(kept["due_at"]) == ringing + timedelta(days=1)


def test_stop_leaves_the_music_playing(brain, make_session):
    # Stop is for what rings and what Nova says - pressed while a song plays under an
    # announcement, the song carries on.
    session = make_session()
    stopped = []
    session.speaker = SimpleNamespace(stop=lambda kinds: stopped.append(list(kinds)), close=lambda: None)
    brain.clock.set_timer(60, satellite="bedroom")
    brain.clock._tick(time.time() + 61)
    session.activity = "speaking"

    session.stop_what_rings_and_speaks()

    assert stopped == [["reply", "announcement"]]
    assert not brain.clock.is_ringing()


def test_the_device_is_looked_up_until_found_then_now_and_then(make_session):
    # Often until Home Assistant has taken in the device's announcement, then now and
    # then, in case the user has moved it to another room.
    found, asked, waited = [False, False, True, True], [], []

    class Stopping:
        """Stands in for the session closing, which comes after the fourth wait."""

        def wait(self, timeout):
            waited.append(timeout)
            return len(waited) == 4

        def set(self):
            pass

    session = make_session()
    session.home = SimpleNamespace(find_device=lambda identifier: asked.append(identifier) or found.pop(0), area=None)
    session.device = SimpleNamespace(identifier="nova_home_assistant", stop=lambda: None)
    session._stop_looking_up = Stopping()
    session._look_up_device()

    assert asked == ["nova_home_assistant"] * 4
    assert waited == [30, 30, 300, 300]


def test_the_room_found_in_home_assistant_is_kept(brain, make_session):
    # So the brain knows which satellites share a room, and still does after a restart.
    session = make_session()
    _looked_up(session, ("Study", "devbedroom"), (None, None))

    assert brain.rooms.area("bedroom") == "Study"
    assert SatelliteRooms(str(brain.rooms.path)).area("bedroom") == "Study"


def test_a_session_closed_before_it_runs_never_starts_its_device(connect, make_session):
    # Replaced by its satellite connecting again before it ran - the brain closes it
    # first. Its device started regardless, and stayed connected for good, with the
    # same MQTT client id as the new session's.
    satellite, pi = connect()
    session = make_session(satellite)
    happened = []
    session.device = Device(happened)
    session.home = SimpleNamespace(find_device=lambda identifier: True, area=None)
    session.close()
    session.run()

    assert happened == ["stopped"]
    assert not any(thread.name.startswith("ha-device-lookup") for thread in threading.enumerate())


@pytest.fixture
def spotify(brain, monkeypatch):
    """Spotify as each session's player, with its keys set and never signed in, so nothing goes to Spotify."""
    brain.config.apply({("music", "player"): "spotify"})
    monkeypatch.setenv("SPOTIFY_CLIENT_ID", "client-id")
    monkeypatch.setenv("SPOTIFY_CLIENT_SECRET", "client-secret")
    monkeypatch.setenv("SPOTIFY_REDIRECT_URI", "http://127.0.0.1:8888/callback")
    monkeypatch.setattr(spotify_controller, "spotify_oauth", lambda **kwargs: None)
    monkeypatch.setattr(spotify_controller.SpotifyController, "_authenticate", lambda self: False)
    monkeypatch.setattr(session_module, "make_player", music.make_player)


def test_each_session_plays_on_its_own_satellites_speaker(brain, connect, make_session, spotify):
    bedroom = make_session(connect("bedroom", speaker="Bedroom Pi")[0])
    kitchen = make_session(connect("kitchen", speaker="Kitchen Pi")[0])

    assert isinstance(bedroom.music_player, spotify_controller.SpotifyController)
    assert bedroom.music_player.device_name == "Bedroom Pi"
    assert kitchen.music_player.device_name == "Kitchen Pi"


def test_a_satellite_that_doesnt_say_uses_the_brains_name(brain, connect, make_session, spotify):
    # As one from before satellites said - which plays where every satellite did then.
    brain.config.apply({("spotify", "device_name"): "Living Room"})
    assert make_session(connect("bedroom")[0]).music_player.device_name == "Living Room"


# What's playing in the satellite's room

def _playing(*players):
    """A media watcher which has read these players, each as (entity, name, area, device, source), and title if given."""
    rows = [dict(zip(("entity_id", "name", "area", "device", "source", "title"), player)) for player in players]
    watcher = MediaWatcher(SimpleNamespace(playing_media=lambda: rows), on_change=lambda: None)
    watcher.check()
    return watcher


def _in_room(session, area, device_id):
    """Puts a session's satellite in a room, on its own device in Home Assistant."""
    session.home = SimpleNamespace(area=area, device_id=device_id)
    return session


def test_each_satellite_hears_whats_playing_in_its_own_room(brain, connect, make_session):
    bedroom = _in_room(make_session(connect("bedroom")[0]), "Bedroom", "devbedroom")
    kitchen = _in_room(make_session(connect("kitchen", "kitchen-pi.local")[0]), "Kitchen", "devkitchen")
    brain.connected_sessions = lambda: [bedroom, kitchen]
    brain.media = _playing(("media_player.bedroom_tv", "Bedroom TV", "Bedroom", "devtv", None),
                           ("media_player.radio", "Radio", "Kitchen", "devradio", None))
    assert bedroom.playing_here() == ["Bedroom TV"]
    assert kitchen.playing_here() == ["Radio"]


def test_nothing_on_any_connected_satellites_device_or_speaker_counts(brain, connect, make_session):
    brain.config.apply({("spotify", "device_name"): "Voice-Assistant"})
    bedroom = _in_room(make_session(connect("bedroom")[0]), "Bedroom", "devbedroom")
    kitchen = _in_room(make_session(connect("kitchen", "kitchen-pi.local", speaker="Kitchen Pi")[0]),
                       "Kitchen", "devkitchen")
    brain.connected_sessions = lambda: [bedroom, kitchen]
    brain.media = _playing(
        # The kitchen satellite's own device, though it's in the bedroom's room.
        ("media_player.kitchen_pi", "Kitchen Pi", "Bedroom", "devkitchen", None),
        # Spotify on the kitchen satellite's speaker, and on the brain's, which the bedroom one plays on.
        ("media_player.spotify_a", "Spotify A", "Bedroom", None, " kitchen pi"),
        ("media_player.spotify_b", "Spotify B", "Bedroom", None, "voice-assistant "),
        ("media_player.bedroom_tv", "Bedroom TV", "Bedroom", "devtv", "HDMI 1"))
    assert bedroom.playing_here() == ["Bedroom TV"]


def test_a_session_counts_its_own_device_before_the_brain_has_it(brain, connect, make_session):
    bedroom = _in_room(make_session(connect("bedroom")[0]), "Bedroom", "devbedroom")
    brain.connected_sessions = lambda: []
    brain.media = _playing(("media_player.bedroom_pi", "Bedroom Pi", "Bedroom", "devbedroom", None))
    assert bedroom.playing_here() == []


def test_nothing_plays_here_without_a_watcher_home_assistant_or_a_room(brain, connect, make_session):
    session = make_session(connect("bedroom")[0])
    brain.connected_sessions = lambda: [session]
    brain.media = _playing(("media_player.bedroom_tv", "Bedroom TV", "Bedroom", "devtv", None))
    # No Home Assistant set up here.
    assert session.home is None and session.playing_here() == []
    _in_room(session, None, None)
    assert session.playing_here() == []
    _in_room(session, "Bedroom", "devbedroom")
    assert session.playing_here() == ["Bedroom TV"]
    brain.media = None
    assert session.playing_here() == []


class _Claude:
    """Stands in for the Anthropic client, answering every request with these content blocks."""

    def __init__(self, *content):
        self.content = list(content)
        self.requests = []
        self.messages = self

    def create(self, **request):
        self.requests.append(request)
        return SimpleNamespace(content=self.content, stop_reason="tool_use")


def _film_heard(brain, connect, make_session, monkeypatch, playing):
    """
    A session in the Bedroom hearing "Turn the lights off, Jack." with these players there, each as
    _playing has them, which Claude takes for speech from what's playing - beside working the lights.
    """
    monkeypatch.setattr(network, "online", lambda: True)
    satellite, pi = connect()
    session = _in_room(make_session(satellite), "Bedroom", "devbedroom")
    brain.connected_sessions = lambda: [session]
    brain.media = _playing(*playing)
    session.llm.client = _Claude(SimpleNamespace(type="tool_use", id="t1", name="not_for_me", input={}),
                                 SimpleNamespace(type="tool_use", id="t2", name="set_lights",
                                                 input={"on": False, "light": "light.lamp"}))
    run, held = [], []
    session.actions.execute = run.append
    session.music = session.conversation.music = SimpleNamespace(
        hold=lambda: held.append("hold"), release=lambda: held.append("release"), wait=lambda: None)
    brain.stt.texts = ["Turn the lights off, Jack."]
    feed = AudioFeed()
    feed.feed(said())
    feed.end()
    session._converse({"talked_over": False, "feed": feed})
    return session, pi, run, held


def test_speech_from_whats_playing_here_is_ignored_and_the_music_comes_back(brain, connect, make_session,
                                                                            monkeypatch):
    session, pi, run, held = _film_heard(brain, connect, make_session, monkeypatch,
                                         [("media_player.bedroom_tv", "Bedroom TV", "Bedroom", "devtv", None)])
    assert "Playing in this room: Bedroom TV.] Turn the lights off, Jack." in \
        session.llm.client.requests[0]["messages"][-1]["content"]
    # Nothing said, played, run or listened for - and the music back as after any reply.
    assert run == [] and brain.tts.said == [] and pi.messages("play_stream") == []
    assert [message["name"] for message in pi.messages("play_sound")] == ["listening.wav"]
    assert pi.messages("listen") == [] and session.llm.history == []
    assert held == ["hold", "release"] and session.activity == "idle"


def test_not_for_me_with_nothing_playing_here_is_said_to_be_not_caught(brain, connect, make_session, monkeypatch):
    # Playing in the kitchen, which isn't where this satellite is.
    session, _, run, held = _film_heard(brain, connect, make_session, monkeypatch,
                                        [("media_player.radio", "Radio", "Kitchen", "devradio", None)])
    assert "Playing" not in session.llm.client.requests[0]["messages"][-1]["content"]
    assert run == [] and brain.tts.said == ["I didn't catch that."]
    assert held == ["hold", "release"]


class _Finding:
    """Stands in for a session's Home Assistant, finding its satellite in each (room, device) given in turn."""

    def __init__(self, *found):
        self.found = list(found)
        self.area = self.device_id = None

    def find_device(self, identifier):
        self.area, self.device_id = self.found.pop(0)
        return self.device_id is not None


def _looked_up(session, *found):
    """Has the session look its device up once for each (room, device) given, then close."""
    session.home = _Finding(*found)
    session.device = SimpleNamespace(identifier="nova_bedroom_pi", stop=lambda: None)
    waits = []
    session._stop_looking_up = SimpleNamespace(wait=lambda timeout: waits.append(timeout) or len(waits) == len(found),
                                               set=lambda: None)
    session._look_up_device()


def test_a_satellite_whose_room_becomes_known_while_a_film_plays_is_sent_its_state(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    brain.connected_sessions = lambda: [session]
    brain.media = _playing(("media_player.bedroom_tv", "Bedroom TV", "Bedroom", "devtv", None))
    # As after a restart: the satellite was sent its state as it connected, before its room was known.
    _looked_up(session, (None, None), ("Bedroom", "devbedroom"))
    assert session.playing_here() == ["Bedroom TV"]
    assert wait_for(lambda: len(pi.messages("state")) == 1)


def test_a_satellite_is_sent_its_state_each_time_its_room_or_device_changes(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    brain.connected_sessions = lambda: [session]
    brain.media = _playing()
    _looked_up(session, ("Bedroom", "devbedroom"), ("Bedroom", "devbedroom"), ("Kitchen", "devbedroom"),
               ("Kitchen", "devother"), ("Kitchen", "devother"))
    assert wait_for(lambda: len(pi.messages("state")) == 3)
    time.sleep(0.2)
    assert len(pi.messages("state")) == 3


def test_a_room_found_without_a_media_watcher_sends_nothing(brain, connect, make_session):
    satellite, pi = connect()
    _looked_up(make_session(satellite), ("Bedroom", "devbedroom"))
    time.sleep(0.2)
    assert pi.messages("state") == []


# How sure the satellite must be of its wake word

def _wake_confidence_sent(session, pi):
    """Has the session send its state, and returns the wake confidence the satellite got."""
    before = len(pi.messages("state"))
    assert session.send_state()
    assert wait_for(lambda: len(pi.messages("state")) == before + 1)
    return pi.messages("state")[-1]["wake_confidence"]


def test_the_satellite_is_sent_a_surer_wake_word_while_something_plays_in_its_room(brain, connect, make_session):
    satellite, pi = connect()
    session = _in_room(make_session(satellite), "Bedroom", "devbedroom")
    brain.connected_sessions = lambda: [session]
    brain.media = _playing()
    assert _wake_confidence_sent(session, pi) == 0.5
    brain.media = _playing(("media_player.bedroom_tv", "Bedroom TV", "Bedroom", "devtv", None))
    assert _wake_confidence_sent(session, pi) == 0.75
    # Something playing in another room doesn't count here.
    brain.media = _playing(("media_player.radio", "Radio", "Kitchen", "devradio", None))
    assert _wake_confidence_sent(session, pi) == 0.5


class _HasSong:
    """A satellite's own player with a song, playing or paused - as Nova's own player or Feishin's says it."""

    def __init__(self, title):
        self.title = title

    def current_track(self):
        return {"success": True, "track": self.title, "artist": "Band"}

    def close(self):
        pass


def _pi_beside_a_pc(brain, connect, make_session, pc=None):
    """A Pi and a PC in one room, each on its own device in Home Assistant: the Pi's session, its link, and the PC's session."""
    satellite, pi = connect()
    bedroom = _in_room(make_session(satellite), "Bedroom", "devbedroom")
    pc = _in_room(pc or make_session(connect("pc", "pc.local")[0]), "Bedroom", "devnovapc")
    brain.connected_sessions = lambda: [bedroom, pc]
    return bedroom, pi, pc


def test_novas_music_shown_by_the_computers_own_player_leaves_the_pi_beside_it_the_usual_wake_word(
        brain, connect, make_session):
    # Windows shows Nova's music in its media controls, and so in the computer's own media player in Home
    # Assistant, which is on a device of its own, not Nova's: it was taken for a film, and the Pi in the same
    # room needed a surer wake word for as long as the music played.
    bedroom, pi, pc = _pi_beside_a_pc(brain, connect, make_session)
    pc.music_player = _HasSong("Song")
    brain.media = _playing(("media_player.pc", "PC", "Bedroom", "devagent", None, "song "))
    assert _wake_confidence_sent(bedroom, pi) == 0.5


def test_feishins_music_shown_by_the_computers_own_player_leaves_the_pi_beside_it_the_usual_wake_word(
        brain, connect, make_session, computer_music):
    session, pc, pc_link, happened = computer_music("feishin")
    pc_link.say("feishin_state", state=FEISHIN_PLAYING)
    assert wait_for(lambda: session.music_player.is_playing())
    bedroom, pi, _ = _pi_beside_a_pc(brain, connect, make_session, session)
    brain.media = _playing(("media_player.pc", "PC", "Bedroom", "devagent", None, "Song"))
    assert _wake_confidence_sent(bedroom, pi) == 0.5


def test_a_film_on_the_computer_playing_novas_music_still_makes_the_pi_beside_it_surer(brain, connect, make_session):
    bedroom, pi, pc = _pi_beside_a_pc(brain, connect, make_session)
    pc.music_player = _HasSong("Song")
    brain.media = _playing(("media_player.pc", "PC", "Bedroom", "devagent", None, "The Film"))
    assert _wake_confidence_sent(bedroom, pi) == 0.75
    # One which says nothing of what it plays, too.
    brain.media = _playing(("media_player.pc", "PC", "Bedroom", "devagent", None, None))
    assert _wake_confidence_sent(bedroom, pi) == 0.75


# Home Assistant's registry with one HASS.Agent PC: its own device, and the integration's second one
# for the same machine, which holds its media player - see pc.own_devices.
def _agent_pc(device, name):
    maker = {"name": name, "maker": "HASS.Agent Team", "model": "HASS.Agent"}
    entries = [Entry(f"sensor.{device}_cpu", "mqtt", device, None, f"{device}_cpu", "CPU Load", (), False),
               Entry(f"media_player.{device}", "hass_agent", f"{device}player", None, f"{device}_player", None, (), False)]
    return entries, {device: maker, f"{device}player": dict(maker)}


def _registry(*pcs):
    entries, devices = [], {}
    for pc_entries, pc_devices in pcs:
        entries += pc_entries
        devices.update(pc_devices)
    return Snapshot(entries={entry.entity_id: entry for entry in entries}, devices=devices, areas={}, read_at=0.0)


def _pi_beside_a_pc_playing_a_film(brain, connect, make_session, registry=None):
    """
    A Pi and a PC's satellite in one room, with the PC's own media player in Home Assistant playing a
    film: the Pi's session, its link, and the PC's satellite, which hasn't yet found whether its
    microphone hears its speaker.
    """
    computer = connect("pc", "pc.local", push_to_talk=True, machine="pc", conversations=True)[0]
    bedroom, pi, pc = _pi_beside_a_pc(brain, connect, make_session, pc=make_session(computer))
    registry = registry or _registry(_agent_pc("devagent", "Desk PC"))
    for session, device in ((bedroom, "devbedroom"), (pc, "devnovapc")):
        session.home = SimpleNamespace(area="Bedroom", device_id=device, snapshot=lambda: registry)
    brain.media = _playing(("media_player.devagent", "Desk PC", "Bedroom", "devagentplayer", None, "The Film"))
    return bedroom, pi, computer


def test_a_film_in_a_computers_headphones_leaves_the_pi_beside_it_the_usual_wake_word(brain, connect, make_session):
    # Home Assistant shows the PC's player playing whether the sound is in the room or in his ears, and the
    # Pi beside it needed 0.75 for about four hours a day: about four in ten ordinary "Hey Nova"s dropped.
    bedroom, pi, computer = _pi_beside_a_pc_playing_a_film(brain, connect, make_session)
    # Not yet learnt either way: when in doubt, the surer wake word.
    assert _wake_confidence_sent(bedroom, pi) == 0.75
    computer.speaker_unheard = True
    assert bedroom.playing_here() == []
    assert _wake_confidence_sent(bedroom, pi) == 0.5
    # Anything else in the room still counts, beside it.
    brain.media = _playing(("media_player.devagent", "Desk PC", "Bedroom", "devagentplayer", None, "The Film"),
                           ("media_player.bedroom_tv", "Bedroom TV", "Bedroom", "devtv", None))
    assert bedroom.playing_here() == ["Bedroom TV"]
    assert _wake_confidence_sent(bedroom, pi) == 0.75


@pytest.mark.parametrize("found", [False, None], ids=["plays aloud", "not learnt yet"])
def test_a_film_on_a_computer_which_hasnt_found_headphones_makes_the_pi_beside_it_surer(brain, connect, make_session,
                                                                                         found):
    bedroom, pi, computer = _pi_beside_a_pc_playing_a_film(brain, connect, make_session)
    computer.speaker_unheard = found
    assert bedroom.playing_here() == ["Desk PC"]
    assert _wake_confidence_sent(bedroom, pi) == 0.75


def test_a_film_on_a_computer_whose_satellite_isnt_connected_makes_the_pi_beside_it_surer(brain, connect, make_session):
    bedroom, pi, computer = _pi_beside_a_pc_playing_a_film(brain, connect, make_session)
    computer.speaker_unheard = True
    assert _wake_confidence_sent(bedroom, pi) == 0.5
    # Nova closed on the PC, or the PC's link lost: what it last found there is no longer known.
    brain.connected_sessions = lambda: [bedroom]
    assert bedroom.playing_here() == ["Desk PC"]
    assert _wake_confidence_sent(bedroom, pi) == 0.75


def test_headphones_at_one_computer_say_nothing_of_another_computers_player(brain, connect, make_session):
    # Two PCs in Home Assistant and none chosen for the satellite: which is its own can't be told.
    two = _registry(_agent_pc("devagent", "Desk PC"), _agent_pc("devother", "Study PC"))
    bedroom, pi, computer = _pi_beside_a_pc_playing_a_film(brain, connect, make_session, registry=two)
    computer.speaker_unheard = True
    assert _wake_confidence_sent(bedroom, pi) == 0.75
    # Chosen on the settings page, its own player is left out and the other PC's still counts.
    brain.rooms.set_pc_device("pc", "devagent")
    assert _wake_confidence_sent(bedroom, pi) == 0.5
    brain.media = _playing(("media_player.devother", "Study PC", "Bedroom", "devotherplayer", None, "A Video"))
    assert _wake_confidence_sent(bedroom, pi) == 0.75


def test_headphones_found_count_for_nothing_until_home_assistants_registry_is_read(brain, connect, make_session):
    bedroom, pi, computer = _pi_beside_a_pc_playing_a_film(brain, connect, make_session)
    computer.speaker_unheard = True
    for session in brain.connected_sessions():
        session.home.snapshot = lambda: None
    assert _wake_confidence_sent(bedroom, pi) == 0.75


def test_spotify_is_never_asked_its_song_for_the_wake_word(brain, connect, make_session, spotify, monkeypatch):
    # Each state sent would be a request to Spotify's servers: Home Assistant's Spotify player shows the song instead.
    asked = []
    monkeypatch.setattr(spotify_controller.SpotifyController, "current_track", lambda self: asked.append(self))
    bedroom, pi, pc = _pi_beside_a_pc(brain, connect, make_session)
    brain.media = _playing(("media_player.pc", "PC", "Bedroom", "devagent", None, "Song"))
    assert _wake_confidence_sent(bedroom, pi) == 0.75
    assert asked == []


def test_a_player_which_cant_say_its_song_leaves_the_state_to_be_sent(brain, connect, make_session, caplog):
    bedroom, pi, pc = _pi_beside_a_pc(brain, connect, make_session)
    pc.music_player = SimpleNamespace(current_track=lambda: 1 / 0, close=lambda: None)
    brain.media = _playing(("media_player.pc", "PC", "Bedroom", "devagent", None, "Song"))
    assert _wake_confidence_sent(bedroom, pi) == 0.75
    assert "Couldn't read the song on the pc satellite" in caplog.text


def test_the_satellite_is_sent_the_usual_wake_confidence_beside_the_one_in_force(brain, connect, make_session):
    # So it can log a wake which only the raised one dropped, which left no trace anywhere.
    satellite, pi = connect()
    session = _in_room(make_session(satellite), "Bedroom", "devbedroom")
    brain.connected_sessions = lambda: [session]
    brain.media = _playing(("media_player.bedroom_tv", "Bedroom TV", "Bedroom", "devtv", None))
    assert _wake_confidence_sent(session, pi) == 0.75
    assert pi.messages("state")[-1]["usual_wake_confidence"] == 0.5
    # As the setting is now, and the same as the one in force while nothing plays.
    brain.config.apply({("thresholds", "wake_word_confidence"): 0.6})
    assert _wake_confidence_sent(session, pi) == 0.75
    assert pi.messages("state")[-1]["usual_wake_confidence"] == 0.6
    brain.media = _playing()
    assert _wake_confidence_sent(session, pi) == 0.6
    assert pi.messages("state")[-1]["usual_wake_confidence"] == 0.6


def test_the_wake_confidence_is_never_lower_while_something_plays(brain, connect, make_session):
    satellite, pi = connect()
    session = _in_room(make_session(satellite), "Bedroom", "devbedroom")
    brain.connected_sessions = lambda: [session]
    brain.media = _playing(("media_player.bedroom_tv", "Bedroom TV", "Bedroom", "devtv", None))
    # Read as it's sent, as the longest request is, so a save reaches it with no restart.
    brain.config.apply({("thresholds", "wake_word_confidence"): 0.6,
                        ("thresholds", "media_wake_word_confidence"): 0.4})
    assert _wake_confidence_sent(session, pi) == 0.6


def test_without_a_media_watcher_the_satellite_is_sent_the_normal_wake_confidence(brain, connect, make_session):
    satellite, pi = connect()
    session = _in_room(make_session(satellite), "Bedroom", "devbedroom")
    # No Home Assistant, so no watcher.
    assert brain.media is None
    assert _wake_confidence_sent(session, pi) == 0.5
    brain.config.apply({("thresholds", "wake_word_confidence"): 0.7})
    assert _wake_confidence_sent(session, pi) == 0.7


@pytest.mark.parametrize("left", [None, True, "0.6", float("nan")])
def test_a_wake_setting_thats_not_a_number_is_taken_as_its_default(brain, connect, make_session, left):
    # Left empty in config.yaml by hand, max() would raise as a film played - and with it
    # the catch-up of a satellite connecting, which couldn't then reach the brain at all.
    satellite, pi = connect()
    session = _in_room(make_session(satellite), "Bedroom", "devbedroom")
    brain.connected_sessions = lambda: [session]
    film = _playing(("media_player.bedroom_tv", "Bedroom TV", "Bedroom", "devtv", None))

    brain.config.apply({("thresholds", "wake_word_confidence"): left,
                        ("thresholds", "media_wake_word_confidence"): 0.8})
    brain.media = _playing()
    assert _wake_confidence_sent(session, pi) == 0.5
    brain.media = film
    assert _wake_confidence_sent(session, pi) == 0.8

    brain.config.apply({("thresholds", "wake_word_confidence"): 0.6,
                        ("thresholds", "media_wake_word_confidence"): left})
    assert _wake_confidence_sent(session, pi) == 0.75
    brain.media = _playing()
    assert _wake_confidence_sent(session, pi) == 0.6


def test_what_plays_in_a_satellites_room_is_logged_as_it_starts_and_stops(brain, connect, make_session, caplog):
    # So a satellite that was hard to wake can be traced to what Home Assistant said was
    # playing - a browser tab left on, say.
    caplog.set_level(logging.INFO, logger="voice_assistant.session")
    satellite, pi = connect()
    session = _in_room(make_session(satellite), "Bedroom", "devbedroom")
    brain.connected_sessions = lambda: [session]

    def logged():
        return [message for message in caplog.messages if "playing in the" in message]

    brain.media = _playing()
    _wake_confidence_sent(session, pi)
    assert logged() == []
    brain.media = _playing(("media_player.firefox", "Firefox", "Bedroom", "devpc", None),
                           ("media_player.bedroom_tv", "Bedroom TV", "Bedroom", "devtv", None))
    _wake_confidence_sent(session, pi)
    _wake_confidence_sent(session, pi)
    brain.media = _playing(("media_player.firefox", "Firefox", "Bedroom", "devpc", None))
    _wake_confidence_sent(session, pi)
    brain.media = _playing()
    _wake_confidence_sent(session, pi)
    _wake_confidence_sent(session, pi)
    assert logged() == [
        "Something's playing in the bedroom satellite's room (Bedroom TV, Firefox), so its wake word needs 0.75",
        "Nothing's playing in the bedroom satellite's room now, so its wake word needs 0.5"]


# How sure the satellite must be it's the user's voice

def _voice_check_sent(session, pi):
    """Has the session send its state, and returns the voice check the satellite got."""
    before = len(pi.messages("state"))
    assert session.send_state()
    assert wait_for(lambda: len(pi.messages("state")) == before + 1)
    return pi.messages("state")[-1]["voice_check"]


def test_the_satellite_is_sent_the_voice_check_as_it_is_set_each_time(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    brain.connected_sessions = lambda: [session]
    assert _voice_check_sent(session, pi) == 0.2
    # Read as it's sent, so a save reaches it with no restart - and 0, no check, is sent as 0.
    brain.config.apply({("thresholds", "voice_check"): 0.6})
    assert _voice_check_sent(session, pi) == 0.6
    brain.config.apply({("thresholds", "voice_check"): 0})
    assert _voice_check_sent(session, pi) == 0


@pytest.mark.parametrize("left", [None, True, "0.6", float("nan")])
def test_a_voice_check_thats_not_a_number_is_taken_as_its_default(brain, connect, make_session, left):
    # Left empty in config.yaml by hand, it would otherwise stop the state from being sent at all.
    satellite, pi = connect()
    session = make_session(satellite)
    brain.config.apply({("thresholds", "voice_check"): left})
    assert _voice_check_sent(session, pi) == 0.2


def test_two_states_sent_at_once_arrive_in_the_order_they_were_read(brain, connect, make_session):
    # The media watcher, the settings page and the device lookup each send on a thread of their own. Were
    # one's older state to arrive after another's newer one, the normal wake word would stay on for a film.
    satellite, pi = connect()
    session = _in_room(make_session(satellite), "Bedroom", "devbedroom")
    brain.connected_sessions = lambda: [session]
    brain.media = _playing()
    sent, sending, carry_on = [], threading.Event(), threading.Event()

    def set_state(volumes, muted, longest_request=None, wake_confidence=None, voice_check=None, screen_orb=None,
                  app=None, usual_wake_confidence=None):
        # The first send stalls on the way, as one to a satellite slow to read can.
        if not sending.is_set():
            sending.set()
            carry_on.wait(5)
        sent.append(wake_confidence)
        return True

    satellite.set_state = set_state
    first = threading.Thread(target=session.send_state)
    first.start()
    assert sending.wait(5)
    # A film starts while the first is on its way.
    brain.media = _playing(("media_player.bedroom_tv", "Bedroom TV", "Bedroom", "devtv", None))
    second = threading.Thread(target=session.send_state)
    second.start()
    # Long enough for the second to have been sent, had it not waited for the first.
    second.join(0.3)
    carry_on.set()
    first.join(5)
    second.join(5)
    assert not first.is_alive() and not second.is_alive()
    assert sent == [0.5, 0.75]


def test_closing_a_session_ends_every_thread_it_started(connect, make_session, monkeypatch):
    # A satellite which connects again gets a new session, and the old one's threads
    # held the whole of it - Navidrome's waited for something to play for ever.
    satellite, pi = connect()
    monkeypatch.setattr(session_module, "make_player", lambda config, speaker, volume, spotify_speaker=None, **kwargs: NavidromePlayer(
        "http://navidrome.local:4533", "nova", "secret", speaker, volume))
    before = set(threading.enumerate())
    session = make_session(satellite)
    session.device = Device([])
    session.home = SimpleNamespace(find_device=lambda identifier: True, area=None)
    running(session)
    assert wait_for(lambda: any(lookup.name.startswith("ha-device-lookup") for lookup in threading.enumerate()))
    started = [started for started in threading.enumerate() if started not in before]
    assert "navidrome" in [started.name for started in started]

    session.close()
    for left in started:
        left.join(2)
    assert [left.name for left in started if left.is_alive()] == []


def test_the_satellite_is_in_home_assistant_only_while_its_session_runs(connect, make_session):
    # And the device is looked up from the start, until the satellite goes.
    satellite, pi = connect()
    session = make_session(satellite)
    happened, looked_up = [], threading.Event()

    def find_device(identifier):
        looked_up.set()
        return True

    session.device = Device(happened)
    session.home = SimpleNamespace(find_device=find_device, area=None)
    thread = running(session)
    assert looked_up.wait(2)
    pi.go()
    thread.join(2)

    assert not thread.is_alive() and happened == ["started", "stopped"]
    # The lookup ends straight away, rather than at its next check minutes later.
    for lookup in threading.enumerate():
        if lookup.name.startswith("ha-device-lookup"):
            lookup.join(1)
            assert not lookup.is_alive()


def test_a_sessions_actions_read_batteries_from_the_brains_watcher(brain, make_session):
    # One watcher for the brain, so a spoken answer and a warning are the same reading.
    brain.batteries = object()
    assert make_session().actions.batteries is brain.batteries


def test_a_sessions_actions_read_football_from_the_brain(brain, make_session):
    # A session names the followed teams to Claude as it starts, so it asks for them.
    asked = []
    brain.football = SimpleNamespace(names=lambda: asked.append("names") or ["Stevenage"], known_as=lambda: [])
    session = make_session()
    assert session.actions.football is brain.football
    tools = {tool["name"]: tool for tool in session.llm.tools}
    assert asked and tools["get_football"]["description"].endswith(" The user follows: Stevenage.")


def test_a_sessions_actions_read_the_news_from_the_brain(brain, make_session):
    # One for the brain, so a site which refused a search is left out for every satellite.
    brain.news = object()
    session = make_session()
    assert session.actions.news is brain.news and session.llm.news is brain.news
    assert "get_news" in {tool["name"] for tool in session.llm.tools}


def test_a_sessions_actions_read_the_brains_calendar(brain, make_session):
    # One Google calendar for the brain, rather than one for each satellite - and its
    # activities are what the local rules hear.
    words = {"gym": "gym", "gyms": "gym"}
    brain.calendar = SimpleNamespace(activity_words=lambda: words, activity_calendars=dict)
    session = make_session()
    assert session.actions.calendar is brain.calendar and session.intents.activities() is words


def test_a_sessions_local_rules_leave_football_to_claude(brain, make_session):
    # Every name of the teams the brain follows - not only the short ones its tools are told - so that
    # "is Nottingham Forest playing?" isn't taken for a media player.
    known_as = ["Nott'm Forest", "Nottingham Forest"]
    brain.football = SimpleNamespace(names=lambda: ["Nott'm Forest"], known_as=lambda: known_as)
    session = make_session()
    assert session.intents.football() == known_as
    assert session.intents.match("Is Nottingham Forest playing?") is None


def test_a_session_without_football_has_no_teams_for_its_local_rules(brain, make_session):
    assert make_session().intents.football is None


def test_a_sessions_actions_read_listening_stats_from_the_brain(brain, make_session):
    # One for the brain, so every satellite answers from the same snapshot of SoulSync's stats.
    assert "get_listening" not in {tool["name"] for tool in make_session().llm.tools}
    brain.listening = object()
    session = make_session()
    assert session.actions.listening is brain.listening
    assert "get_listening" in {tool["name"] for tool in session.llm.tools}


def test_a_sessions_actions_download_through_the_brain(brain, make_session):
    # One for the brain, so the same thing asked for on two satellites is requested once.
    brain.downloads = object()
    assert make_session().actions.downloads is brain.downloads


def test_a_sessions_actions_read_the_settings_as_they_are_then(brain, make_session):
    # So "find me something new" plays the playlist the settings page names at the time.
    assert make_session().actions.config is brain.config


def test_a_sessions_claude_records_into_the_brains_usage_log(brain, make_session):
    # One log for the brain, so what every satellite's calls cost is added up together.
    brain.usage = object()
    assert make_session().llm.usage is brain.usage


def test_a_sessions_local_rules_know_its_wake_word(brain, make_session):
    # So "Jarvispause." is heard as "pause" by a satellite woken by "Hey Jarvis".
    brain.config.data["assistant"]["wake_word"] = "Hey Jarvis"
    session = make_session()
    assert session.intents.match("Jarvispause.")["actions"][0].tool == "control_playback"


def test_the_wake_word_a_satellite_says_it_listens_for_is_what_comes_off_what_it_hears(brain, connect, make_session):
    # The brain took only its own "Hey Nova" off, so a satellite woken by "Hey Jarvis" had
    # "Jarvis." left in front of every request which caught the end of it.
    satellite, pi = connect(wake_word="Hey Jarvis")
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply())
    brain.stt.texts = ["Jarvis. What time is it?"]
    feed = AudioFeed()
    feed.feed(said())
    feed.end()
    session._handle_interaction(feed, timeline=FakeTimeline())
    assert session.conversation.heard == [("What time is it?", False)]
    # Speech-to-text is told the same, for a recording of nothing but it.
    assert brain.stt.made[0].finished_how["wake_word"] == "Hey Jarvis"
    assert session.intents.match("Jarvispause.")["actions"][0].tool == "control_playback"


def test_a_satellite_which_doesnt_say_its_wake_word_is_heard_by_the_brains_own(brain, connect, make_session):
    # An older satellite, or one pressed to talk.
    brain.config.data["assistant"]["wake_word"] = "Hey Jarvis"
    session = make_session(connect()[0])
    session.conversation = ScriptedConversation(Reply())
    brain.stt.texts = ["Jarvis. What time is it?"]
    feed = AudioFeed()
    feed.feed(said())
    feed.end()
    session._handle_interaction(feed, timeline=FakeTimeline())
    assert session.conversation.heard == [("What time is it?", False)]


def _stand_in_brain(session):
    """
    A brain with only what saying a battery warning or an alert needs: this real session as the
    default satellite's, no ntfy, and the brain's own way of announcing on it, bound to the stand-in
    so that the tests go through the real thing and not a copy of it.
    """
    brain = SimpleNamespace(session_for=lambda satellite: session, ntfy=None)
    brain._announce_on_default = MethodType(Brain._announce_on_default, brain)
    return brain


def _the_brain_says(session, message):
    """
    What Brain._say_battery and Brain._alert return with this real session as the default
    satellite's - they need nothing else of a brain than that and its own way of
    announcing, which _stand_in_brain gives the stand-in.
    """
    from voice_assistant.brain import Brain
    from voice_assistant.ntfy import Alert

    brain = _stand_in_brain(session)
    return Brain._say_battery(brain, message), Brain._alert(brain, Alert("homelab", message, ""))


def test_an_announcement_says_whether_it_was_said_to_the_end(connect, make_session):
    session = make_session(connect()[0])
    assert session.announce("Your phone's battery is down to 5%.") is True


def test_an_announcement_whose_playback_failed_says_it_wasnt_said(connect, make_session):
    session = make_session(connect()[0])

    def fail(*args, **kwargs):
        raise OSError("couldn't play it")

    session.speaker.play_stream = fail
    assert session.announce("Your phone's battery is down to 5%.") is False
    # So a battery warning is held for later, and an alert is kept for "any notifications?".
    assert _the_brain_says(session, "Your phone's battery is down to 5%.") == (False, False)


def test_an_announcement_cut_off_by_the_satellite_going_says_it_wasnt_said(connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    # Held playing, as a satellite part way through a sentence would be.
    pi.held = {1}
    results = []
    saying = threading.Thread(target=lambda: results.append(
        (session.announce("Your phone's battery is down to 5%."),)), daemon=True)
    saying.start()
    assert wait_for(lambda: pi.messages("stream_end"))
    pi.go()
    saying.join(10)
    assert results == [(False,)]
    assert _the_brain_says(session, "Again.") == (False, False)


def test_an_overdue_chime_doesnt_lose_the_words_and_an_overdue_speech_counts_as_said(
        connect, make_session, monkeypatch):
    # A satellite which never says it has finished: each sound is given up on after the slack, and
    # the words after the chime are still said - once. Said once, a battery warning isn't held and retried.
    monkeypatch.setattr(session_module, "PLAYBACK_SLACK", 0.1)
    satellite, pi = connect()
    pi.finishes_nothing = True
    session = make_session(satellite)
    assert session.announce("Your reminder: take the bins out.") is True
    assert len(pi.messages("play_sound")) == 1 and len(pi.messages("play_stream")) == 1
    from voice_assistant.brain import Brain
    brain = _stand_in_brain(session)
    assert Brain._say_battery(brain, "Your phone's battery is down to 5%.") is True
    assert len(pi.messages("play_stream")) == 2


def test_a_stop_during_a_battery_warning_still_counts_as_said(connect, make_session):
    # Home Assistant's Stop, like the wake word, is the user hearing it and silencing it - saying it
    # again would only nag.
    satellite, pi = connect()
    session = make_session(satellite)
    pi.held = {1}
    from voice_assistant.brain import Brain
    brain = _stand_in_brain(session)
    results = []
    saying = threading.Thread(target=lambda: results.append(
        Brain._say_battery(brain, "Your phone's battery is down to 5%.")), daemon=True)
    saying.start()
    assert wait_for(lambda: pi.messages("stream_end"))
    session.stop_what_rings_and_speaks()
    saying.join(10)
    assert results == [True]


class _Talking(ScriptedConversation):
    """A conversation the user is still in, until the test lets it go."""

    def __init__(self):
        super().__init__()
        self.talking, self.let_go = threading.Event(), threading.Event()

    def handle(self, text, follow_up=False, timeline=None, typed=False):
        self.talking.set()
        self.let_go.wait(5)
        return Reply()


def _sound_then(session, then):
    """Has the session's speaker do then as soon as an announcement's sound starts - once."""
    play_file = session.speaker.play_file
    done = []

    def playing(*args, **kwargs):
        playback = play_file(*args, **kwargs)
        if kwargs.get("kind") == "announcement" and not done:
            done.append(True)
            then()
        return playback

    session.speaker.play_file = playing


def test_a_stop_during_a_warnings_sound_stops_its_words_too(connect, make_session):
    # Only the sound stopped, and the words came straight after. The user heard it start
    # and stopped it, so it counts as said, as stopped part way through its words.
    satellite, pi = connect()
    session = make_session(satellite)
    _sound_then(session, session.stop_what_rings_and_speaks)
    assert session.announce("Your phone's battery is down to 5%.") is True
    assert pi.messages("play_stream") == []


def test_the_wake_word_during_an_alerts_sound_leaves_its_words_for_after_the_conversation(brain, connect,
                                                                                          make_session):
    # As a reminder's are. The user may well be asking about something else, and words
    # skipped and counted as said were lost for good: an alert wasn't kept for "any
    # notifications?", nor a battery warning sent to the phone.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = _Talking()
    brain.stt.texts = ["What's the weather?"]
    running(session)

    def woken():
        pi.wake(said())
        assert session.conversation.talking.wait(5)

    _sound_then(session, woken)
    results = []
    saying = threading.Thread(target=lambda: results.append(session.announce("Homelab: the backup failed.")),
                              daemon=True)
    saying.start()
    assert session.conversation.talking.wait(5)
    session.conversation.let_go.set()
    saying.join(10)
    assert results == [True]
    assert [message["kind"] for message in pi.messages("play_stream")] == ["announcement"]

    # Only a Stop during its sound stops them.
    _sound_then(session, session.stop_what_rings_and_speaks)
    assert session.announce("Homelab: the backup failed again.") is True
    assert [message["kind"] for message in pi.messages("play_stream")] == ["announcement"]


def test_a_stop_in_the_conversation_a_wake_word_over_an_alerts_sound_started_is_that_conversations(
        brain, connect, make_session):
    # Not the alert's: its words waited for the conversation, and a Stop in it - of the
    # reply, say - dropped them, though only a Stop during its sound is meant to.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = _Talking()
    brain.stt.texts = ["What's the weather?"]
    running(session)

    def woken():
        pi.wake(said())
        assert session.conversation.talking.wait(5)

    _sound_then(session, woken)
    turns = []
    wait_for_turn = session._wait_for_turn

    def waiting_for_turn(still_wanted=None, gap=None):
        turns.append(True)
        return wait_for_turn(still_wanted, gap)

    session._wait_for_turn = waiting_for_turn
    results = []
    saying = threading.Thread(target=lambda: results.append(session.announce("Homelab: the backup failed.")),
                              daemon=True)
    saying.start()
    # Its sound has played, and its words wait for the conversation.
    assert wait_for(lambda: len(turns) == 2)
    session.stop_what_rings_and_speaks()
    session.conversation.let_go.set()
    saying.join(10)
    assert results == [True]
    assert [message["kind"] for message in pi.messages("play_stream")] == ["announcement"]


def test_an_alert_waiting_on_a_conversation_is_said_after_it_whatever_was_stopped_in_it(brain, connect,
                                                                                      make_session):
    # Only a Stop once its sound has started is the user stopping it.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = _Talking()
    brain.stt.texts = ["What's the weather?"]
    running(session)
    pi.wake(said())
    assert session.conversation.talking.wait(5)
    results = []
    saying = threading.Thread(target=lambda: results.append(session.announce("Homelab: the backup failed.")),
                              daemon=True)
    saying.start()
    time.sleep(0.1)
    session.stop_what_rings_and_speaks()
    session.conversation.let_go.set()
    saying.join(10)
    assert results == [True]
    assert [message["kind"] for message in pi.messages("play_stream")] == ["announcement"]


def test_the_wake_word_during_what_the_clock_rings_leaves_its_words_to_the_clock(brain, connect, make_session):
    # A reminder still ringing once the conversation is over carries on - it's dismissed
    # by the conversation, or Stop, through still_wanted.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = _Talking()
    brain.stt.texts = ["What's the weather?"]
    running(session)

    def woken():
        pi.wake(said())
        assert session.conversation.talking.wait(5)

    _sound_then(session, woken)
    results = []
    saying = threading.Thread(target=lambda: results.append(session.announce(
        "Your reminder: take the bins out.", still_wanted=lambda: True, ringing=True)), daemon=True)
    saying.start()
    assert session.conversation.talking.wait(5)
    session.conversation.let_go.set()
    saying.join(10)
    assert results == [True]
    assert [message["kind"] for message in pi.messages("play_stream")] == ["announcement"]


class _OutlastedWait(threading.Event):
    """
    A conversation going on longer than an announcement waits for one - which runs out
    at once here, rather than after a minute.
    """

    def wait(self, timeout=None):
        return self.is_set()


def test_a_warning_refused_over_a_long_conversation_isnt_counted_as_said(connect, make_session):
    # It went ahead once the wait ran out, while the satellite still had announcements
    # silenced, so its words were refused - and counted as said, so a battery warning
    # was neither said again nor held, and an alert wasn't kept.
    satellite, pi = connect()
    session = make_session(satellite)
    session._idle = _OutlastedWait()
    pi.refusing = True
    assert _the_brain_says(session, "Your phone's battery is down to 5%.") == (False, False)
    assert [message["kind"] for message in pi.messages("play_stream")] == ["announcement", "announcement"]


def test_a_warning_over_a_long_conversation_the_satellite_took_counts_as_said(connect, make_session):
    # The conversation ended just as it went ahead, so the satellite had announcements back.
    satellite, pi = connect()
    session = make_session(satellite)
    session._idle = _OutlastedWait()
    assert _the_brain_says(session, "Your phone's battery is down to 5%.") == (True, True)


# Settings saved while a session is already running

def test_a_pressed_wake_plays_no_listening_sound(brain, connect, make_session):
    # The satellite chimes on the press itself, at once - not after the round trip here.
    satellite, pi = connect()
    session = make_session(satellite)
    brain.stt.texts = ["What time is it?"]
    thread = running(session)

    pi.wake(said(), pressed=True)
    assert wait_for(lambda: brain.tts.said)
    assert pi.messages("play_sound") == []
    session.close()
    thread.join(3)


def test_a_pressed_wake_with_nothing_said_says_nothing(brain, connect, make_session):
    # Pressed and let go with nothing said is the user changing their mind, not a false wake word.
    satellite, pi = connect()
    session = make_session(satellite)
    feed = satellite.listen()
    feed.feed(np.zeros(4 * RATE, np.int16))

    assert session._handle_interaction(feed, timeline=FakeTimeline(), pressed=True) is None
    assert pi.messages("play_sound") == [] and brain.tts.said == []
    assert brain.stt.made[0].cancelled


def test_an_answer_ended_on_a_press_with_nothing_said_says_nothing(brain, connect, make_session):
    # The user changing their mind, as with a press which began a recording.
    satellite, pi = connect()
    session = make_session(satellite)
    feed = satellite.listen()
    feed.feed(np.zeros(RATE // 2, np.int16))
    pi.say("audio_end", reason="pressed")
    assert wait_for(lambda: feed.ended)

    assert session._handle_interaction(feed, follow_up=True, timeline=FakeTimeline()) is None
    assert [message["name"] for message in pi.messages("play_sound")] == ["listening.wav"]
    assert brain.tts.said == []


def test_a_pressed_wake_is_handed_to_the_interaction(make_session, monkeypatch):
    session = make_session()
    seen = []

    def interaction(feed, follow_up=False, timeline=None, pre_roll=None, pressed=False):
        seen.append(pressed)

    monkeypatch.setattr(session, "_handle_interaction", interaction)
    session._answer({"feed": AudioFeed(), "pressed": True})
    session._answer({"feed": AudioFeed()})
    assert seen == [True, False]


def test_a_pressed_wake_starts_a_pressed_conversation(make_session, monkeypatch):
    # So what's said at a press is never dropped as speech from the TV - see Conversation.start.
    session = make_session()
    started = []
    session.conversation = SimpleNamespace(
        start=lambda ringing=None, talked_over=False, pressed=False: started.append(pressed))
    monkeypatch.setattr(session, "_handle_interaction", lambda feed, **kwargs: None)
    session._answer({"feed": AudioFeed(), "pressed": True})
    session._answer({"feed": AudioFeed()})
    assert started == [True, False]


def test_the_listening_blip_is_switched_off_straight_away(brain, connect, make_session):
    # Made before the save, as every satellite's session is when the settings page is used.
    satellite, pi = connect()
    session = make_session(satellite)
    brain.config.apply({("sounds", "listening_enabled"): False})
    feed = AudioFeed()
    feed.feed(np.zeros(4 * RATE, np.int16))

    session._handle_interaction(feed, timeline=FakeTimeline())
    # Neither the blip nor its falling twin for not hearing anything.
    assert pi.messages("play_sound") == []


def test_the_done_chime_is_switched_off_straight_away(brain, connect, make_session, monkeypatch):
    session = make_session(connect()[0])
    # Something ringing which "stop" dismisses, confirmed by the chime.
    monkeypatch.setattr(session.conversation.clock, "is_ringing", lambda satellite=None: True)
    monkeypatch.setattr(session.conversation.clock, "dismiss", lambda satellite=None: {"message": "Okay, stopped."})
    assert session.conversation.handle("stop").sounds == [("success_chime.wav", "general")]

    brain.config.apply({("sounds", "chime_enabled"): False})
    assert session.conversation.handle("stop").sounds == []


def test_the_reminder_sound_is_switched_off_straight_away(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    brain.config.apply({("sounds", "reminder_enabled"): False})

    assert session.announce("Your reminder: take the bins out.") is True
    assert pi.messages("play_sound") == [] and len(pi.messages("play_stream")) == 1


@pytest.mark.parametrize("sound, start", [("alarm_sound.wav", 4.0), ("timer_beep.wav", 0.0),
                                           ("announcement_sound.wav", 0.0)],
                         ids=["an alarm's later burst", "a timer's beep", "a labelled timer's reminder"])
def test_the_reminder_sound_switch_never_silences_what_the_clock_rings(brain, connect, make_session, sound, start):
    # A wake-up alarm which rang silently after its first line would be a missed wake-up.
    satellite, pi = connect()
    session = make_session(satellite)
    brain.config.apply({("sounds", "reminder_enabled"): False})

    session.announce(None, sound, boost=True, start=start, length=2.0, ringing=True)
    assert [message["name"] for message in pi.messages("play_sound")] == [sound]


# The device spoken through

def test_the_device_is_said_with_its_kind_and_the_others_in_its_room(brain, make_session, connect):
    session = make_session(connect(name="pc")[0])
    brain.spoken_name = {"pc": "Nathaniel's PC", "home-assistant": "the bedroom Pi"}.get
    brain.rooms.seen("pc", True)
    brain.room_of = lambda name: ["pc", "home-assistant"]
    assert session._here() == "You're speaking through Nathaniel's PC (push-to-talk). Also in this room: the bedroom Pi."


def test_a_phone_is_said_to_claude_as_the_users_phone_and_tapped_to_talk(brain, make_session, connect):
    session = make_session(connect(name="phone")[0])
    brain.spoken_name = {"phone": "your phone", "home-assistant": "the bedroom Pi"}.get
    brain.rooms.seen("phone", True, "phone")
    brain.room_of = lambda name: ["phone", "home-assistant"]
    assert session._here() == "You're speaking through the user's phone (tap to talk). Also in this room: the bedroom Pi."
    # And as another in the room of the Pi it is speaking through.
    pi = make_session(connect(name="home-assistant")[0])
    brain.room_of = lambda name: ["home-assistant", "phone"]
    assert pi._here() == "You're speaking through the bedroom Pi (wake word). Also in this room: the user's phone."


def test_a_wake_word_satellite_alone_is_said_so(brain, make_session, connect):
    session = make_session(connect(name="home-assistant")[0])
    brain.spoken_name = {"home-assistant": "the bedroom Pi"}.get
    assert session._here() == "You're speaking through the bedroom Pi (wake word)."


def test_something_typed_is_said_to_have_been_typed(brain, make_session, connect):
    session = make_session(connect(name="home-assistant")[0])
    brain.spoken_name = {"home-assistant": "the bedroom Pi"}.get
    session._typing = True
    assert session._here() == ("The user typed this in Home Assistant's Ask Nova box, "
                               "and the reply is said through the bedroom Pi (wake word).")


def test_the_device_failing_to_be_worked_out_costs_only_the_sentence(brain, make_session, connect):
    session = make_session(connect(name="pc")[0])

    def broken(name):
        raise RuntimeError("no rooms")
    brain.room_of = broken
    assert session._here() is None


# Starting and ending an open conversation, by the brain's one OpenConversation

def test_a_session_starts_and_ends_a_conversation_at_its_satellite_by_voice(brain, connect, make_session):
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    session = make_session(connect(conversations=True)[0])
    here = session.satellite.name
    # Said, with no chime: the session's own sound for it comes later.
    reply = session.conversation.handle("Let's talk.")
    assert (reply.say, reply.sounds) == ("Go ahead.", [])
    assert brain.open_conversation.on_at(here)
    reply = session.conversation.handle("That's all.")
    assert (reply.say, reply.sounds) == ("Okay.", [])
    assert not brain.open_conversation.on_at(here) and brain.open_conversation.satellite is None


def test_a_sessions_language_model_is_told_of_the_conversation_and_its_satellite(brain, make_session):
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    session = make_session()
    assert session.llm.open_conversation is brain.open_conversation
    assert session.llm.satellite == session.satellite.name
    # And whether it is being written up, asked of the brain's plans each time - or there are none.
    assert session.llm.writing_plan(7) is False
    brain.plans = SimpleNamespace(writing=lambda number: number == 7)
    assert session.llm.writing_plan(7) is True and session.llm.writing_plan(8) is False


def test_a_session_with_no_conversations_leaves_the_phrases_to_claude(make_session, monkeypatch):
    # The fixture's brain has none, as a test's executor has none.
    session = make_session()
    asked = []
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: asked.append(text) or {
        "response": "Sorry.", "actions": [], "success": True})
    assert session.conversation.handle("Let's talk.").say == "Sorry."
    assert asked == ["Let's talk."]


def test_a_satellite_not_updated_for_conversations_starts_none_and_says_so(brain, connect, make_session):
    # Its turns would be ordinary listens, and a PC not yet updated mutes Windows' microphone again at the end of
    # each - so the phrase is refused, Claude isn't offered the tool, and Home Assistant isn't given the switch.
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    older = make_session(connect("pc")[0])
    assert older.conversation.handle("Let's talk.").say == "This satellite needs updating for conversations."
    assert brain.open_conversation.satellite is None
    assert "start_conversation" not in {tool["name"] for tool in older.actions.tool_schemas()}
    assert older._device_controls().conversations() is False
    # One which knows them has all three.
    updated = make_session(connect("bedroom", conversations=True)[0])
    assert "start_conversation" in {tool["name"] for tool in updated.actions.tool_schemas()}
    assert updated._device_controls().conversations() is True
    assert updated.conversation.handle("Let's talk.").say == "Go ahead."


# An open conversation, turn after turn

# How long a conversation's test waits for its turns to go by, in seconds: each turn records until its pause,
# with the brain's polling and the feed's own wall-clock rules besides, on a machine which may be running the
# whole suite. Long, as it's only ever used up by a test which is failing - and the wait is for a count of turns
# reached, not met exactly, so a wrong turn fails on what was said rather than by timing out.
TURNS = 20


def _in_a_conversation(brain, connect, make_session, *replies, ended=None, **settings):
    """
    A session at a satellite which knows conversations, answering with the replies given, with one
    already on there - as "let's talk" or Home Assistant's switch leaves it.
    """
    brain.open_conversation = OpenConversation(lambda: {"enabled": True, **settings}, ended=ended)
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    session.conversation = ScriptedConversation(*replies)
    assert brain.open_conversation.start(satellite.name) == "started"
    return session, pi


def _ended(session):
    """Ends the conversation as Home Assistant's switch does, once the session has finished with it."""
    session.end_conversation("switch")
    # Given as long as a turn: ending one goes to and fro with the satellite as a turn does - told the
    # conversation's over, and played the falling sound.
    assert wait_for(lambda: session._idle.is_set(), seconds=TURNS)


def _sending_quiet(pi):
    """Has the satellite send quiet without end, as its open microphone does, until it goes."""
    def send():
        try:
            while True:
                pi.send_audio(np.zeros(800, np.int16))
                time.sleep(0.05)
        except (OSError, ValueError):
            pass
    threading.Thread(target=send, daemon=True).start()


def _sounds(pi):
    return [message["name"] for message in pi.messages("play_sound")]


def test_a_reply_in_a_conversation_is_followed_by_listening(brain, connect, make_session):
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Today, you've got..."))
    brain.stt.texts = ["What's on today?"]
    running(session)

    pi.wake(said())
    # Listened for straight after, with no wake word: an open listen, as long as he might take.
    assert wait_for(lambda: pi.messages("listen"))
    assert pi.messages("listen")[0].get("open") is True
    assert brain.tts.said == ["Today, you've got..."] and not session._idle.is_set()
    _ended(session)


def test_outside_a_conversation_a_reply_isnt_followed_by_listening(brain, connect, make_session):
    # Conversations switched on, at a satellite which knows them - but the one on is elsewhere.
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    brain.open_conversation.start("kitchen")
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Which room?", listen_again=True), Reply(say="Okay."))
    brain.stt.texts = ["Turn the lights on.", "The kitchen."]
    pi.answers = [said(before=0)]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("allow") and session._idle.is_set())
    # Only a question's answer is listened for, as ever: an ordinary listen, after the listening sound.
    assert [message.get("open") for message in pi.messages("listen")] == [None]
    assert session.conversation.heard == [("Turn the lights on.", False), ("The kitchen.", True)]
    assert _sounds(pi) == ["listening.wav", "listening.wav"] and pi.messages("conversation") == []


def test_more_than_three_turns(brain, connect, make_session):
    # No limit on turns, nor on questions in a row - and the turn after a question is its answer.
    replies = [Reply(say="One?", listen_again=True), Reply(say="Two."), Reply(say="Three?", listen_again=True),
               Reply(say="Four?", listen_again=True), Reply(say="Five?", listen_again=True), Reply(say="Six.")]
    session, pi = _in_a_conversation(brain, connect, make_session, *replies)
    brain.stt.texts = ["First.", "Second.", "Third.", "Fourth.", "Fifth.", "Sixth."]
    pi.answers = [said(before=0, after=2) for _ in range(5)]
    # The last reply plays on, so no turn after it has begun.
    pi.held = {6}
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 6, seconds=TURNS)
    assert brain.tts.said == ["One?", "Two.", "Three?", "Four?", "Five?", "Six."]
    assert session.conversation.heard == [("First.", False), ("Second.", True), ("Third.", False),
                                          ("Fourth.", True), ("Fifth.", True), ("Sixth.", True)]
    # Each turn not after a question starts afresh, as a wake word does.
    assert len(session.conversation.started) == 2
    assert all(message.get("open") for message in pi.messages("listen"))
    # Its words are made a moment before the satellite is sent them.
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 6)
    pi.say("played", id=pi.messages("play_stream")[5]["id"])
    _ended(session)


def test_a_turn_uses_the_conversations_pause_and_longest_turn(brain, connect, make_session, monkeypatch):
    given = []
    real = session_module.record_until_silence

    def recording(*args, **kwargs):
        given.append(kwargs)
        return real(*args, **kwargs)

    monkeypatch.setattr(session_module, "record_until_silence", recording)
    brain.config.data["thresholds"] = {"press_no_words_seconds": 1.0}
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."), Reply(say="Right."))
    brain.stt.texts = ["Hello.", "And again."]
    pi.answers = [said(before=0, after=2)]
    # The second reply plays on until the test lets it finish.
    pi.held = {2}
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 2, seconds=TURNS)
    ordinary, turn = given
    assert (ordinary["silence_duration"], ordinary["timeout"], ordinary.get("open_wait")) == (0.6, 15.0, None)
    assert ordinary["no_words_after"] == 1.0
    # His pause, his longest turn and the press rules by the conversation's settings, nothing from
    # before the turn, and as long to start as the quiet spell has left.
    assert (turn["silence_duration"], turn["timeout"], turn["no_words_after"], turn["keep_before"]) == (1.5, 90, 1.5, 0)
    assert 290 < turn["open_wait"] <= 300

    # Read as each turn starts, so a change on the settings page is used from the next.
    brain.config.data["conversation"] = {"pause_seconds": 2.5, "longest_turn": 120}
    pi.say("played", id=pi.messages("play_stream")[1]["id"])
    assert wait_for(lambda: len(given) >= 3, seconds=TURNS)
    assert (given[2]["silence_duration"], given[2]["timeout"]) == (2.5, 120)
    _ended(session)


def test_no_listening_sound_between_turns(brain, connect, make_session):
    session, pi = _in_a_conversation(brain, connect, make_session, *[Reply(say="Okay.")] * 4)
    brain.stt.texts = ["One.", "Two.", "Three.", "Four."]
    pi.answers = [said(before=0, after=2) for _ in range(3)]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 4 and len(pi.messages("listen")) >= 4, seconds=TURNS)
    assert brain.tts.said == ["Okay."] * 4
    # The wake word's, and the conversation's own once as its turns begin - none between them.
    assert _sounds(pi) == ["listening.wav", "listening.wav"]
    _ended(session)
    assert _sounds(pi) == ["listening.wav", "listening.wav", "not_heard.wav"]


def test_starting_plays_it_once_and_says_go_ahead(brain, connect, make_session):
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    brain.stt.texts = ["Let's talk.", "What time is it?", "What time is it?"]
    pi.answers = [said(before=0, after=2), said(before=0, after=2)]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 3, seconds=TURNS)
    # Said once, by the start itself, and the satellite told before its first open listen, which the
    # listening sound follows - once.
    assert brain.tts.said[0] == "Go ahead." and brain.tts.said.count("Go ahead.") == 1
    assert [message["on"] for message in pi.messages("conversation")] == [True]
    assert _sounds(pi) == ["listening.wav", "listening.wav"]
    kinds = [message["type"] for message, _ in pi.received if message["type"] in ("conversation", "listen", "play_sound")]
    assert kinds[:4] == ["play_sound", "conversation", "listen", "play_sound"]
    _ended(session)
    assert [message["on"] for message in pi.messages("conversation")] == [True, False]


def test_silence_and_noise_between_turns_say_nothing(brain, connect, make_session):
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."), Reply(say="Right."))
    # Quiet, until the satellite's sending is given up on; a cough heard as nothing; words imagined in
    # noise; and then something said.
    brain.stt.texts = ["Hello.", "", "", FakeTranscription("", imagined=True), "Again."]
    pi.answers = [np.zeros(RATE, np.int16)] + [said(before=0, after=2) for _ in range(3)]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 2, seconds=TURNS)
    assert brain.tts.said == ["Okay.", "Right."]
    assert session.conversation.heard == [("Hello.", False), ("Again.", False)]
    # No falling sound, and the next turn listens.
    assert _sounds(pi) == ["listening.wav", "listening.wav"]
    assert wait_for(lambda: len(pi.messages("listen")) >= 5, seconds=TURNS)
    assert brain.open_conversation.on_at(session.satellite.name)
    _ended(session)


def test_lone_words_between_turns_are_said_nothing_to_and_never_end_the_conversation(brain, connect, make_session,
                                                                                     monkeypatch):
    # Each used to go to Claude and be answered. Ignored, they are no turn at all: they don't put off the
    # quiet spell, and - unlike speech from a film - any number in a row leaves the conversation on.
    given = []
    brain.open_conversation = OpenConversation(lambda: {"enabled": True},
                                               ended=lambda exchanges, number: given.append(exchanges))
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    asked = []
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: asked.append(text) or {
        "response": "Lasso what?", "actions": [], "success": True})
    brain.stt.texts = ["Let's talk.", "Lasso.", "Gold.", "Bus.", "Exactly.", "What time is it?"]
    pi.answers = [said(before=0, after=2) for _ in range(5)]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 2 and len(pi.messages("listen")) >= 6, seconds=TURNS)
    assert asked == [] and brain.tts.said[0] == "Go ahead." and brain.tts.said[1].startswith("It's ")
    assert len(brain.tts.said) == 2 and brain.open_conversation.on_at(satellite.name)
    _ended(session)
    assert [exchange["user"] for exchange in given[0]] == ["What time is it?"]


def test_only_a_turn_heard_with_no_wake_word_press_or_typing_has_a_lone_word_ignored(brain, connect, make_session):
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Which city?", listen_again=True),
                                     Reply(say="Okay."), Reply(say="Right."), Reply(say="Sure."))
    brain.stt.texts = ["Hello.", "Leeds.", "Tomorrow."]
    pi.answers = [said(before=0, after=2), said(before=0, after=2)]
    _sending_quiet(pi)
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 3 and len(pi.messages("listen")) >= 3, seconds=TURNS)
    # Typed while it waits for the next turn: never a mishearing.
    session.ask("Jazz")
    assert wait_for(lambda: len(brain.tts.said) >= 4, seconds=TURNS)
    assert session.conversation.heard == [("Hello.", False), ("Leeds.", True), ("Tomorrow.", False), ("Jazz", False)]
    # After the wake word, no; the answer to a question is told apart by being one; the open turn, yes.
    assert session.conversation.lone[0] is False and session.conversation.lone[2:] == [True, False]
    # Begun on an open listen: the open turns, the one typed into included - which Conversation tells apart by
    # its being typed, as it does a follow-up by its being one.
    # The next open turn may have begun already.
    assert session.conversation.unwoken[:3] == [False, True, True]
    _ended(session)


def test_with_the_setting_off_no_lone_word_is_ignored(brain, connect, make_session):
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."), Reply(say="Right."))
    brain.config.data["conversation"] = {"ignore_lone_words": False}
    brain.stt.texts = ["Hello.", "Leeds."]
    pi.answers = [said(before=0, after=2)]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 2, seconds=TURNS)
    assert session.conversation.lone == [False, False]
    _ended(session)


class _HearsNothing:
    """Stands in for Nemotron, hearing nothing in any recording and counting those it was given."""

    def __init__(self):
        self.recordings = 0

    def start(self):
        self.recordings += 1
        return []

    def add(self, stream, audio):
        stream.append(audio)
        return True

    def words(self, stream):
        return ""

    def finish(self, stream):
        return ""


def test_a_noise_between_turns_is_asked_of_the_second_model_but_not_heard_again(brain, connect, make_session):
    # Heard again said twice, and then after "Please", it took 2.5 to 4.4 seconds on the brain, during which
    # the conversation heard nothing that was said - for what was a cough or a door five times in eight.
    from voice_assistant.speech_to_text import NemotronSpeechToText

    session, pi = _in_a_conversation(brain, connect, make_session)
    nemotron = _HearsNothing()
    second = SimpleNamespace(given=[], transcribe=lambda audio: second.given.append(len(audio)) or "")
    brain.stt = NemotronSpeechToText(nemotron, fallback=second)
    timeline = FakeTimeline()

    def turn(**how):
        feed = AudioFeed()
        feed.feed(said(before=0))
        feed.end()
        assert session._handle_interaction(feed, timeline=timeline, **how) is None
        return nemotron.recordings

    # The second model is still asked, which finds a lone "Stop." in a tenth of a second.
    assert turn(open_turn=True) == 1 and len(second.given) == 1
    assert timeline.notes["heard_again"] == "nothing" and brain.tts.said == []
    # The answer to a question is being waited for, and a press is deliberate: each is heard again, as a
    # request the wake word began is.
    assert turn(open_turn=True, follow_up=True) == 3
    assert turn(open_turn=True, pressed=True) == 5
    assert turn() == 7 and brain.tts.said == ["I didn't catch that."]


def test_a_command_mid_conversation_runs_locally(brain, connect, make_session, monkeypatch):
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    asked = []
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: asked.append(text) or {
        "response": "Sure.", "actions": [], "success": True})
    brain.stt.texts = ["Let's talk.", "Pause the music."]
    pi.answers = [said(before=0, after=2)]
    running(session)

    pi.wake(said())
    # Heard as a fresh request, so the everyday command is Nova's own, not Claude's.
    assert wait_for(lambda: len(pi.messages("listen")) >= 2, seconds=TURNS)
    assert brain.stt.made[1].finished_with is not None
    assert asked == []
    _ended(session)


def test_a_turn_after_a_question_is_its_answer(brain, connect, make_session):
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Which room?", listen_again=True),
                                     Reply(say="The kitchen lights are on."))
    brain.stt.texts = ["Turn the lights on.", "The kitchen."]
    pi.answers = [said(before=0, after=2)]
    # The answer's reply plays on, so no turn after it has begun.
    pi.held = {2}
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 2, seconds=TURNS)
    # Both turns heard, and the answer's reply said.
    assert [made.text for made in brain.stt.made[:2]] == ["Turn the lights on.", "The kitchen."]
    assert brain.tts.said == ["Which room?", "The kitchen lights are on."]
    # Its answer - with the conversation not started again for it, so a yes to it confirms.
    assert session.conversation.heard == [("Turn the lights on.", False), ("The kitchen.", True)]
    assert session.conversation.started == [False]
    assert pi.messages("listen")[0].get("open") is True
    # Its words are made a moment before the satellite is sent them.
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 2)
    pi.say("played", id=pi.messages("play_stream")[1]["id"])
    _ended(session)


def test_a_noise_heard_before_the_answer_to_a_question_leaves_the_question_standing(brain, connect, make_session):
    # Only the turn straight after a question was its answer, so a cough, words imagined in noise or a film's
    # line heard first used it up: the real answer was then a fresh request, and what a yes would have done
    # was forgotten.
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Which room?", listen_again=True),
                                     Reply(not_for_me=True), Reply(say="The kitchen lights are on."),
                                     Reply(say="And off again."))
    brain.stt.texts = ["Turn the lights on.", "", FakeTranscription("", imagined=True), "He was never going to.",
                       "The kitchen.", "Now turn them off."]
    pi.answers = [said(before=0, after=2) for _ in range(5)]
    # The last reply plays on, so no turn after it has begun - which would start the conversation a third time.
    pi.held = {3}
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 3, seconds=TURNS)
    assert brain.tts.said == ["Which room?", "The kitchen lights are on.", "And off again."]
    # Each still the answer - and the turn after it is answered is a fresh request, as ever.
    assert session.conversation.heard == [("Turn the lights on.", False), ("He was never going to.", True),
                                          ("The kitchen.", True), ("Now turn them off.", False)]
    # Not started again until then, so what a yes would do is still there for it.
    assert len(session.conversation.started) == 2
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3)
    pi.say("played", id=pi.messages("play_stream")[2]["id"])
    _ended(session)


def test_a_question_which_may_not_stand_is_used_up_by_the_first_noise(brain, connect, make_session):
    # One which would shut down a computer: a cough, or a film's line, heard before the answer uses it up, so
    # a "yes" heard after it is a fresh request, with the conversation started afresh for it.
    class AboutPower(ScriptedConversation):
        def question_may_stand(self):
            return False

    session, pi = _in_a_conversation(brain, connect, make_session)
    session.conversation = AboutPower(Reply(say="Shut down the PC?", listen_again=True), Reply(say="Yes to what?"),
                                      Reply(say="Shut down the PC?", listen_again=True), Reply(not_for_me=True),
                                      Reply(say="Yes to what?"))
    brain.stt.texts = ["Shut down the PC.", "", "Yes.", "Shut down the PC.", "He was never going to.", "Yes."]
    pi.answers = [said(before=0, after=2) for _ in range(5)]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 4, seconds=TURNS)
    assert session.conversation.heard == [("Shut down the PC.", False), ("Yes.", False), ("Shut down the PC.", False),
                                          ("He was never going to.", True), ("Yes.", False)]
    _ended(session)


def test_an_answer_typed_after_a_noise_is_still_the_answer(brain, connect, make_session):
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Which room?", listen_again=True),
                                     Reply(say="The kitchen lights are on."))
    brain.stt.texts = ["Turn the lights on.", ""]
    pi.answers = [said(before=0, after=2)]
    _sending_quiet(pi)
    running(session)

    pi.wake(said())
    # The noise has been heard as nothing, and the wait for the answer has begun again.
    assert wait_for(lambda: len(pi.messages("listen")) >= 2, seconds=TURNS)
    session.ask("The kitchen")
    assert wait_for(lambda: len(brain.tts.said) >= 2, seconds=TURNS)
    assert session.conversation.heard == [("Turn the lights on.", False), ("The kitchen", True)]
    _ended(session)


def test_the_quiet_spell_ends_it_and_says_so(brain, connect, make_session):
    # A quiet spell of a little over a second.
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."), idle_minutes=0.02)
    brain.stt.texts = ["Hello."]
    _sending_quiet(pi)
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 2 and session._idle.is_set(), seconds=TURNS)
    assert brain.tts.said == ["Okay.", "I'll leave it there."]
    assert [message["on"] for message in pi.messages("conversation")] == [True, False]
    assert _sounds(pi) == ["listening.wav", "listening.wav", "not_heard.wav"]
    assert brain.open_conversation.satellite is None


def test_three_turns_not_for_nova_end_it(brain, connect, make_session):
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."),
                                     *[Reply(not_for_me=True)] * 3)
    brain.stt.texts = ["Hello.", "A line of a film.", "Another.", "And another."]
    pi.answers = [said(before=0, after=2) for _ in range(3)]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 2 and session._idle.is_set(), seconds=TURNS)
    assert brain.tts.said == ["Okay.", "I'll leave it there."]
    assert len(session.conversation.heard) == 4
    assert [message["on"] for message in pi.messages("conversation")] == [True, False]
    assert _sounds(pi)[-1] == "not_heard.wav"
    assert brain.open_conversation.satellite is None


def test_an_end_phrase_ends_it_with_okay(brain, connect, make_session):
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    brain.stt.texts = ["Let's talk.", "That's all."]
    pi.answers = [said(before=0, after=2)]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 2 and session._idle.is_set(), seconds=TURNS)
    # "Okay." from the end itself, and nothing more said: he asked.
    assert brain.tts.said == ["Go ahead.", "Okay."]
    assert [message["on"] for message in pi.messages("conversation")] == [True, False]
    assert _sounds(pi) == ["listening.wav", "listening.wav", "not_heard.wav"]
    assert len(pi.messages("listen")) == 1 and brain.open_conversation.satellite is None


def test_stop_with_novas_name_after_it_ends_it(brain, connect, make_session):
    # A word and then "Nova" or "over" is how the wake word's end is misheard in front of a request, and was
    # taken off every turn: so this was heard as nothing, dropped without a sound, and the conversation stayed
    # on. No wake word begins a turn of one, so the words are the user's.
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    brain.stt.texts = ["Let's talk.", "Stop, Nova."]
    pi.answers = [said(before=0, after=2)]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 2 and session._idle.is_set(), seconds=TURNS)
    assert brain.tts.said == ["Go ahead.", "Okay."]
    assert [message["on"] for message in pi.messages("conversation")] == [True, False]
    assert brain.open_conversation.satellite is None


def test_a_request_said_before_the_end_command_is_done_and_the_conversation_ends(brain, connect, make_session):
    # As two sentences in one turn, the timer was dropped and only "Okay." said.
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    brain.stt.texts = ["Let's talk.", "Set a timer for ten minutes. End the conversation."]
    pi.answers = [said(before=0, after=2)]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 2 and session._idle.is_set(), seconds=TURNS)
    assert len(brain.clock.overview(satellite=satellite.name)["timers"]) == 1
    # What the request says, and then the falling sound for the end.
    assert brain.tts.said == ["Go ahead.", "Timer set for 10 minutes."] and _sounds(pi)[-1] == "not_heard.wav"
    assert [message["on"] for message in pi.messages("conversation")] == [True, False]
    assert brain.open_conversation.satellite is None


def test_goodbye_with_novas_name_after_it_ends_it(brain, connect, make_session, monkeypatch):
    # Heard whole, it was still Claude's to end, as the rule for the end phrases took no name after them.
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    asked = []
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: asked.append(text) or {
        "response": "Goodbye!", "actions": [], "success": True})
    brain.stt.texts = ["Let's talk.", "Goodbye, Nova."]
    pi.answers = [said(before=0, after=2)]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 2, seconds=TURNS)
    assert brain.tts.said == ["Go ahead.", "Okay."] and asked == []
    assert wait_for(lambda: session._idle.is_set(), seconds=TURNS)
    assert [message["on"] for message in pi.messages("conversation")] == [True, False]
    assert brain.open_conversation.satellite is None


def test_a_turn_of_a_word_before_nova_or_over_is_heard_whole(brain, connect, make_session):
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."), Reply(say="Bye."),
                                     Reply(say="From the top, then."))
    brain.stt.texts = ["Hello.", "Goodbye, Nova.", "Start over."]
    pi.answers = [said(before=0, after=2), said(before=0, after=2)]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 3, seconds=TURNS)
    assert session.conversation.heard == [("Hello.", False), ("Goodbye, Nova.", False), ("Start over.", False)]
    # Speech-to-text is told as well, so it neither blanks them as only the wake word nor hears them again.
    assert [made.finished_how["misheard"] for made in brain.stt.made[:3]] == [True, False, False]
    _ended(session)


def test_an_answer_and_a_press_have_no_wake_word_misheard_in_front_either(brain, connect, make_session):
    # Only a recording the wake word began can hold the end of it: "No, Nova." in answer to a question was
    # dropped, with "I didn't catch that." after it had been heard three more times.
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Shall I?", listen_again=True), Reply(say="Okay."),
                                                Reply(say="From the top, then."))
    brain.stt.texts = ["Turn over, shut the blinds.", "No, Nova.", "Start over."]
    pi.answers = [said(before=0)]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(pi.messages("allow")) == 1 and session._idle.is_set())
    pi.wake(said(), pressed=True)
    assert wait_for(lambda: len(pi.messages("allow")) == 2 and session._idle.is_set())
    # After the wake word its misheard end is taken off, as ever.
    assert session.conversation.heard == [("Shut the blinds.", False), ("No, Nova.", True), ("Start over.", False)]
    assert [made.finished_how["misheard"] for made in brain.stt.made] == [True, False, False]


def test_a_conversation_whose_satellite_goes_ends_quietly(brain, connect, make_session, caplog):
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."))
    brain.stt.texts = ["Hello."]
    thread = running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("listen"))
    pi.go()
    thread.join(5)

    # Nobody's there to be told anything, and nothing is left on.
    assert not thread.is_alive()
    assert brain.tts.said == ["Okay."] and brain.open_conversation.satellite is None
    assert [record for record in caplog.records if record.levelno >= logging.ERROR] == []


def test_a_session_let_go_of_leaves_the_next_conversation_at_its_satellite_alone(brain, connect, make_session):
    # Replaced as its satellite connected again, while it finished a slow turn: by then a new conversation may
    # have begun there, which is the new session's - not the old one's to write into, or to end.
    given = []
    session, _ = _in_a_conversation(brain, connect, make_session, ended=lambda exchanges, number: given.append(exchanges))
    session._conversing = True
    session.close()
    talk, here = brain.open_conversation, session.satellite.name
    # As the brain ends it, letting the session go - and the new one starts another.
    talk.end("gone", satellite=here)
    assert talk.start(here) == "started"

    session._noted_in_conversation("Hello.", Reply(say="Hi."))
    for _ in range(3):
        session._noted_in_conversation("A line of a film.", Reply(not_for_me=True))
    session.end_conversation("failed")
    session._leave_conversation()
    assert talk.on_at(here)
    talk.end("said")
    assert given[-1] == []


def test_a_turn_whose_conversation_ended_as_it_was_answered_isnt_noted_in_the_next_one_begun_there(
        brain, connect, make_session):
    # Switched off in Home Assistant while "let's make a plan" was being answered, and the turn then began the
    # next conversation itself: heard in the one before, it was noted as the new one's first exchange, and went
    # into its plan.
    ended, noted = [], []
    talk = brain.open_conversation = OpenConversation(
        lambda: {"enabled": True}, ended=lambda exchanges, number: ended.append(exchanges),
        answered=lambda exchanges, number: noted.append(exchanges))
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    here = satellite.name
    assert talk.start(here) == "started"

    class EndedAndBegunAgain(ScriptedConversation):
        def handle(self, text, follow_up=False, timeline=None, typed=False):
            self.heard.append((text, follow_up))
            # As the switch does, from Home Assistant's thread - and then the turn's own start.
            talk.end("switch", satellite=here)
            assert talk.start(here) == "started"
            return Reply(say="Go ahead. I'll write it up as we go.")

    session.conversation = EndedAndBegunAgain()
    brain.stt.texts = ["Let's make a plan."]
    feed = AudioFeed()
    feed.feed(said())
    feed.end()
    session._handle_interaction(feed, timeline=FakeTimeline())

    assert session.conversation.heard == [("Let's make a plan.", False)] and talk.on_at(here)
    # Nothing for a plan to be kept up to date from, and nothing in the new conversation as it ends.
    assert noted == []
    talk.end("said")
    assert ended[-1] == []


class _Plans:
    """Stands in for Plans: which conversations were asked to be written up, each "over" unless it's on."""

    ready = True

    def __init__(self, talk):
        self.talk = talk
        self.marked = []

    def mark(self, satellite, number):
        self.marked.append(number)
        return "started" if self.talk.number_at(satellite) == number else "over"

    def writing(self, number):
        return False


def test_a_slow_turn_of_a_session_let_go_of_cant_end_move_up_or_mark_the_next_conversation_there(
        brain, connect, make_session):
    # Its satellite connected again while a web search or the bigger model was waited for, and the new session
    # began a conversation of its own: what the old turn then runs was asked for in the one before.
    brain.open_conversation = talk = OpenConversation(lambda: {"enabled": True})
    brain.plans = plans = _Plans(talk)
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    here = satellite.name
    assert talk.start(here) == "started"
    results = []

    class LetGoOfMidTurn(ScriptedConversation):
        def handle(self, text, follow_up=False, timeline=None, typed=False):
            self.heard.append((text, follow_up))
            # As Brain._let_go does - and then the new session's start.
            session.close()
            session.satellite.close()
            talk.end("gone", satellite=here)
            assert talk.start(here) == "started"
            results.extend(session.actions.execute(Action(tool))
                           for tool in ("end_conversation", "use_bigger_model", "write_up_plan"))
            return Reply(say="Okay.")

    session.conversation = LetGoOfMidTurn()
    brain.stt.texts = ["Write that up, then that's all."]
    thread = running(session)
    pi.wake(said())
    thread.join(TURNS)

    assert not thread.is_alive() and len(session.conversation.heard) == 1
    # Still on, on the usual model, and not marked to be written up.
    assert talk.on_at(here) and not talk.bigger
    assert talk.number_at(here) not in plans.marked
    assert [result.ok for result in results] == [False, False, False]


def _let_go_of_mid_turn(brain, connect, make_session, start):
    """
    A session whose satellite drops and connects again while its "let's talk" turn is still being answered: the
    brain lets it go - closing it and its satellite, and ending any conversation on there, which is none - and
    then the turn's own start runs, as start(session) does it. Returns the session once its turn is over.
    """
    session, pi = _a_session_with_conversations(brain, connect, make_session)
    here = session.satellite.name

    class LetGoOfMidTurn(ScriptedConversation):
        def handle(self, text, follow_up=False, timeline=None, typed=False):
            self.heard.append((text, follow_up))
            # As Brain._let_go does.
            session.close()
            session.satellite.close()
            brain.open_conversation.end("gone", satellite=here)
            start(session)
            return Reply(say="Go ahead.")

    session.conversation = LetGoOfMidTurn()
    brain.stt.texts = ["Let's talk."]
    thread = running(session)
    pi.wake(said())
    thread.join(TURNS)
    assert not thread.is_alive() and session.conversation.heard == [("Let's talk.", False)]
    return session


def test_a_session_let_go_of_cant_start_a_conversation(brain, connect, make_session):
    # Nothing would be heard - and nothing would end it, so the switch would show it on, the room's other
    # satellite be kept quiet and the next request there drop into it, with nobody listening.
    results = []
    _let_go_of_mid_turn(brain, connect, make_session,
                        lambda session: results.append(session.actions.execute(Action("start_conversation"))))
    assert not results[0].ok
    assert brain.open_conversation.satellite is None


def test_a_conversation_a_session_let_go_of_started_itself_is_ended(brain, connect, make_session):
    # Its start was past the check as the session was let go of, and nothing else would end it.
    _let_go_of_mid_turn(brain, connect, make_session, lambda session: session.actions.start_conversation())
    assert brain.open_conversation.satellite is None


def test_a_conversation_a_session_let_go_of_started_is_left_to_a_newer_session_which_began_it(
        brain, connect, make_session):
    # Asked for there again, the newer session has taken it up as its own, so it's that one's to end.
    newer = make_session(connect(conversations=True)[0])
    newer._conversing = True
    brain.session_for = lambda name: newer
    session = _let_go_of_mid_turn(brain, connect, make_session, lambda session: session.actions.start_conversation())
    assert brain.open_conversation.on_at(session.satellite.name)


def test_a_turn_which_goes_wrong_ends_the_conversation_and_says_so(brain, connect, make_session, monkeypatch):
    # Rather than every turn after it going wrong the same way, one straight after another.
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."))
    brain.stt.texts = ["Hello."]
    listen = session.satellite.listen

    def broken(open=False):
        if open:
            raise RuntimeError("no microphone")
        return listen()

    monkeypatch.setattr(session.satellite, "listen", broken)
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) >= 3 and session._idle.is_set(), seconds=TURNS)
    assert brain.tts.said == ["Okay.", "Sorry, something went wrong there. Try again.", "I'll leave it there."]
    assert [message["on"] for message in pi.messages("conversation")] == [True, False]
    assert _sounds(pi)[-1] == "not_heard.wav" and brain.open_conversation.satellite is None


def test_ending_from_another_thread_stops_the_listen(brain, connect, make_session):
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."))
    brain.stt.texts = ["Hello."]
    _sending_quiet(pi)
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("listen"))
    time.sleep(0.2)
    session.end_conversation("switch")
    # The listen is stopped there and then, and the turns fall out - with the falling sound, and
    # nothing said, as it was his doing.
    assert wait_for(lambda: session._idle.is_set())
    recording = pi.messages("listen")[0]["recording"]
    assert any(message.get("recording") == recording for message in pi.messages("stop_listening"))
    assert brain.tts.said == ["Okay."] and len(pi.messages("listen")) == 1
    assert [message["on"] for message in pi.messages("conversation")] == [True, False]
    assert _sounds(pi)[-1] == "not_heard.wav"
    # One on at another satellite isn't this session's to end.
    brain.open_conversation.start("kitchen")
    session.end_conversation("switch")
    assert brain.open_conversation.on_at("kitchen")


def test_ended_while_nova_speaks_its_reply_finishes_and_nothing_more_is_listened_for(brain, connect,
                                                                                        make_session):
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."),
                                     Reply(say="Today, you've got..."))
    brain.stt.texts = ["Hello.", "What's on today?"]
    pi.answers = [said(before=0, after=2)]
    pi.held = {2}
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 2, seconds=TURNS)
    session.end_conversation("switch")
    time.sleep(0.2)
    reply = pi.messages("play_stream")[1]["id"]
    assert not any(message.get("id") == reply for message in pi.messages("stop"))
    pi.say("played", id=reply)
    assert wait_for(lambda: session._idle.is_set())
    assert len(pi.messages("listen")) == 1
    assert [message["on"] for message in pi.messages("conversation")] == [True, False]


def test_a_question_said_as_the_conversation_is_ended_from_elsewhere_isnt_listened_for(brain, connect,
                                                                                       make_session):
    # Muted, or switched off in Home Assistant, as a reply which asks something is said: the conversation is over,
    # so the microphone isn't opened again for an ordinary answer.
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."),
                                     Reply(say="Which room?", listen_again=True))
    brain.stt.texts = ["Hello.", "Turn the lights on."]
    pi.answers = [said(before=0, after=2), said(before=0, after=2)]
    pi.held = {2}
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 2, seconds=TURNS)
    session.end_conversation("switch")
    pi.say("played", id=pi.messages("play_stream")[1]["id"])
    assert wait_for(lambda: session._idle.is_set(), seconds=TURNS)
    assert len(pi.messages("listen")) == 1 and brain.tts.said == ["Okay.", "Which room?"]
    assert _sounds(pi) == ["listening.wav", "listening.wav", "not_heard.wav"]


def test_a_typed_question_as_the_conversation_is_ended_from_elsewhere_is_left_unasked(brain, connect,
                                                                                      make_session):
    # Nor is a typed answer waited for: what's typed next is a fresh request.
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."),
                                     Reply(say="Which room?", listen_again=True))
    brain.stt.texts = ["Hello."]
    pi.held = {2}
    _sending_quiet(pi)
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("listen"), seconds=TURNS)
    session.ask("Turn the lights on.")
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 2, seconds=TURNS)
    session.end_conversation("switch")
    pi.say("played", id=pi.messages("play_stream")[1]["id"])
    assert wait_for(lambda: session._idle.is_set(), seconds=TURNS)
    assert session._typed_question is None


def test_ended_is_given_every_exchange(brain, connect, make_session):
    given = []
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="One."), Reply(not_for_me=True),
                                     Reply(say="Three.", claude_answered=True), ended=lambda exchanges, number: given.append(exchanges))
    brain.stt.texts = ["First.", "Second.", "Third."]
    pi.answers = [said(before=0, after=2), said(before=0, after=2)]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(pi.messages("listen")) >= 3, seconds=TURNS)
    _ended(session)
    # Each turn Nova answered, and by what - not the one taken for speech from what's playing.
    assert [(exchange["user"], exchange["assistant"], exchange["model"]) for exchange in given[0]] == [
        ("First.", "One.", "local"), ("Third.", "Three.", session.llm.model_name)]


def test_something_typed_mid_conversation_is_a_turn(brain, connect, make_session):
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."),
                                     Reply(say="Lunch, then the gym."), Reply(say="Then tea."))
    brain.stt.texts = ["Hello."]
    _sending_quiet(pi)
    pi.held = {2}
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("listen"))
    # Typed while it waits: the listen is ended for it, and it's the next turn.
    session.ask("What's next?")
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 2, seconds=TURNS)
    recording = pi.messages("listen")[0]["recording"]
    assert any(message.get("recording") == recording for message in pi.messages("stop_listening"))
    # Typed while a reply is said: the turn after it.
    session.ask("And then?")
    pi.say("played", id=pi.messages("play_stream")[1]["id"])
    assert wait_for(lambda: len(brain.tts.said) >= 3, seconds=TURNS)
    assert session.conversation.heard == [("Hello.", False), ("What's next?", False), ("And then?", False)]
    # And it carries on.
    assert wait_for(lambda: len(pi.messages("listen")) >= 2, seconds=TURNS)
    assert brain.open_conversation.on_at(session.satellite.name)
    _ended(session)


def test_a_session_waiting_for_a_turn_is_still_moving(brain, connect, make_session):
    # Waiting for him to start can go on for the whole quiet spell, far past the watchdog's allowance
    # for a session which is still - see Brain.last_moved.
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."))
    brain.stt.texts = ["Hello."]
    _sending_quiet(pi)
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("listen"))
    time.sleep(1.5)
    assert session.activity == "listening" and time.monotonic() - session.moved_at < 0.5
    _ended(session)


# Home Assistant's Conversation switch

def _a_session_with_conversations(brain, connect, make_session, **settings):
    """A session at a satellite which knows conversations, with none on, and the real conversation answering it."""
    brain.open_conversation = OpenConversation(lambda: {"enabled": True, **settings})
    satellite, pi = connect(conversations=True)
    return make_session(satellite), pi


def test_turning_it_on_starts_one_and_listens(brain, connect, make_session, monkeypatch):
    session, pi = _a_session_with_conversations(brain, connect, make_session)
    here = session.satellite.name
    # What the model's history is, as the conversation is begun: the stale is forgotten as at any wake, which
    # does nothing once a conversation is on.
    on_when_forgotten = []
    monkeypatch.setattr(session.llm, "forget_stale_history",
                        lambda: on_when_forgotten.append(brain.open_conversation.on_at(here)))
    _sending_quiet(pi)
    running(session)

    session._device_controls().set_conversation(True)

    # The listening sound is sent just after the listen, so both are waited for.
    assert wait_for(lambda: pi.messages("listen") and _sounds(pi))
    # The same words as the phrase, said here, then the open listen and its listening sound, as after "let's talk".
    assert brain.tts.said == ["Go ahead."] and _sounds(pi) == ["listening.wav"]
    assert pi.messages("listen")[0].get("open") is True
    kinds = [message["type"] for message, _ in pi.received if message["type"] in ("play_stream", "play_sound", "listen")]
    assert kinds == ["play_stream", "listen", "play_sound"]
    assert brain.open_conversation.on_at(here) and session._device_controls().in_conversation()
    assert [message["on"] for message in pi.messages("conversation")] == [True]
    # Before it was on, as for the phrase said - the open turn's own start after is one for a conversation which
    # is on, and forgets nothing.
    assert on_when_forgotten[0] is False
    _ended(session)


def test_turning_it_off_ends_it_with_the_falling_sound_and_nothing_said(brain, connect, make_session):
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."))
    brain.stt.texts = ["Hello."]
    _sending_quiet(pi)
    running(session)
    pi.wake(said())
    assert wait_for(lambda: pi.messages("listen"))
    assert session._device_controls().in_conversation()

    session._device_controls().set_conversation(False)

    assert wait_for(lambda: session._idle.is_set())
    assert not session._device_controls().in_conversation()
    recording = pi.messages("listen")[0]["recording"]
    assert any(message.get("recording") == recording for message in pi.messages("stop_listening"))
    # Nothing but his reply to "Hello." said: it was his doing, so no "I'll leave it there.".
    assert brain.tts.said == ["Okay."] and _sounds(pi)[-1] == "not_heard.wav"
    assert [message["on"] for message in pi.messages("conversation")] == [True, False]
    # Off with none on does nothing.
    session._device_controls().set_conversation(False)
    assert brain.tts.said == ["Okay."]


def test_turning_it_on_while_one_runs_elsewhere_stays_off_and_says_so(brain, connect, make_session):
    session, pi = _a_session_with_conversations(brain, connect, make_session)
    brain.spoken_name = {"pc": "the PC"}.get
    assert brain.open_conversation.start("pc") == "started"
    running(session)

    session._device_controls().set_conversation(True)

    assert wait_for(lambda: brain.tts.said and session._idle.is_set())
    assert brain.tts.said == ["We're already talking at the PC."]
    # Nothing started here, nor listened for, and the one at the PC carries on.
    assert pi.messages("listen") == [] and _sounds(pi) == [] and pi.messages("conversation") == []
    assert not session._device_controls().in_conversation() and brain.open_conversation.on_at("pc")


def test_turning_it_on_at_a_muted_pi_is_refused_as_the_phrase_is(brain, connect, make_session):
    session, pi = _a_session_with_conversations(brain, connect, make_session)
    session.set_muted(True)
    running(session)

    session._device_controls().set_conversation(True)

    assert wait_for(lambda: brain.tts.said and session._idle.is_set())
    assert brain.tts.said == ["The microphone's muted."]
    assert brain.open_conversation.satellite is None and pi.messages("listen") == []


def test_turning_it_on_while_conversations_are_off_says_so(brain, connect, make_session):
    # A switch Home Assistant still showed for a moment after the setting was turned off. Typed, the phrase would
    # be left to Claude, who would answer it as chat.
    session, pi = _a_session_with_conversations(brain, connect, make_session, enabled=False)
    controls = session._device_controls()
    assert controls.conversations() is False
    running(session)

    controls.set_conversation(True)

    assert wait_for(lambda: brain.tts.said)
    assert brain.tts.said == ["Conversations are switched off."]
    assert brain.open_conversation.satellite is None and pi.messages("listen") == []


def test_the_switch_is_only_there_with_conversations(brain, connect, make_session):
    # The fixture's brain has none.
    satellite, pi = connect()
    session = make_session(satellite)
    controls = session._device_controls()
    assert controls.conversations() is False and controls.in_conversation() is False
    # Off with none on does nothing: nothing said, played or queued, and no end noted.
    controls.set_conversation(False)
    assert brain.tts.said == [] and pi.messages("play_sound") == [] and pi.messages("play_stream") == []
    assert session._typed.empty() and session._ended_by is None


def test_turning_it_on_where_one_is_already_running_starts_nothing_more(brain, connect, make_session):
    session, pi = _in_a_conversation(brain, connect, make_session)
    session._device_controls().set_conversation(True)
    assert session._typed.empty()


def test_turning_it_on_is_never_taken_for_the_answer_to_a_typed_question(brain, connect, make_session):
    session, pi = _a_session_with_conversations(brain, connect, make_session)
    now = time.monotonic()
    # A question asked of something typed is open, so what's typed now would be its answer.
    session._typed_question = (now - 1, now + 60)

    session._device_controls().set_conversation(True)

    wake = session._next_typed()
    assert wake["typed"] == "let's talk" and wake["follow_up"] is False


def _busy(session):
    """Has the session busy, as an announcement being said or a timer ringing does: no typed request is taken."""
    assert session._announcing.acquire(timeout=1)
    return session._announcing.release


def test_two_taps_on_the_switch_while_the_session_is_busy_start_one_conversation(brain, connect, make_session):
    session, pi = _a_session_with_conversations(brain, connect, make_session)
    _sending_quiet(pi)
    free = _busy(session)
    controls = session._device_controls()
    # Home Assistant shows the switch off until the start is taken, so it's tapped again.
    controls.set_conversation(True)
    controls.set_conversation(True)
    assert session._typed.qsize() == 1
    running(session)
    time.sleep(3 * session_module.WAKE_CHECK)
    assert brain.tts.said == []

    free()

    assert wait_for(lambda: pi.messages("listen"))
    time.sleep(3 * session_module.WAKE_CHECK)
    # One "Go ahead.", and the listening sound for the start, after the open listen - not lost to a second start.
    assert brain.tts.said == ["Go ahead."] and _sounds(pi) == ["listening.wav"]
    kinds = [message["type"] for message, _ in pi.received if message["type"] in ("play_stream", "play_sound", "listen")]
    assert kinds == ["play_stream", "listen", "play_sound"]
    assert session._typed.empty() and brain.open_conversation.on_at(session.satellite.name)
    _ended(session)


def test_turning_it_off_cancels_a_start_still_waiting(brain, connect, make_session):
    session, pi = _a_session_with_conversations(brain, connect, make_session)
    free = _busy(session)
    controls = session._device_controls()
    controls.set_conversation(True)
    controls.set_conversation(False)
    running(session)

    free()

    # Taken, and dropped: nothing said, played, listened for or started, and "a conversation never starts by itself".
    assert wait_for(lambda: session._typed.empty())
    time.sleep(3 * session_module.WAKE_CHECK)
    assert brain.tts.said == [] and _sounds(pi) == [] and pi.messages("listen") == []
    assert brain.open_conversation.satellite is None
    # And the switch works again afterwards.
    controls.set_conversation(True)
    assert wait_for(lambda: brain.tts.said == ["Go ahead."])
    _ended(session)


def test_a_start_waiting_is_dropped_if_a_conversation_began_here_meanwhile(brain, connect, make_session):
    session, pi = _a_session_with_conversations(brain, connect, make_session)
    session._device_controls().set_conversation(True)
    assert brain.open_conversation.start(session.satellite.name) == "started"
    assert session._next_typed() is None
    assert session._typed.empty() and brain.tts.said == []


def test_a_start_waiting_when_conversations_are_switched_off_is_refused_not_sent_to_claude(brain, connect,
                                                                                         make_session, monkeypatch):
    settings = {"enabled": True}
    brain.open_conversation = OpenConversation(lambda: settings)
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    asked = []
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: asked.append(text) or {
        "response": "Sorry.", "actions": [], "success": True})
    free = _busy(session)
    session._device_controls().set_conversation(True)
    settings["enabled"] = False
    running(session)

    free()

    assert wait_for(lambda: brain.tts.said)
    assert brain.tts.said == ["Conversations are switched off."]
    assert asked == [] and brain.open_conversation.satellite is None and pi.messages("listen") == []


# What goes off by itself during a conversation

def _announcing(session, *args, **kwargs):
    """Announces on a thread of its own, as the clock and the brain's watchers do - giving it, and a list of what it gives."""
    results = []
    thread = threading.Thread(target=lambda: results.append(session.announce(*args, **kwargs)), daemon=True)
    thread.start()
    return thread, results


def _announced(pi):
    """What was played as an announcement, in order: each sound by its name, and "words" for each stream."""
    return [message.get("name", "words") for message, _ in pi.received
            if message["type"] in ("play_sound", "play_stream") and message["kind"] == "announcement"]


def _played(pi):
    """Every sound and stream the brain started, in order: each sound by its name, and each stream by its kind."""
    return [message.get("name", message["kind"]) for message, _ in pi.received
            if message["type"] in ("play_sound", "play_stream")]


def test_a_timer_due_mid_conversation_rings_at_the_next_gap(brain, connect, make_session):
    # Not held until the conversation ends, which could be half an hour - nor said while Nova speaks, or while
    # he does: in the next gap, once a second has gone by with no speech in it.
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."), Reply(say="Right."))
    brain.stt.texts = ["Hello.", "What about Tuesday?"]
    # The first reply plays on until the test lets it finish.
    pi.held = {1}
    heard = _open_microphone(pi, after=1)
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("play_stream"))
    first, rang = _announcing(session, "Timer for five minutes.", sound="timer_beep.wav", still_wanted=lambda: True,
                              ringing=True)
    time.sleep(0.5)
    assert _announced(pi) == []
    pi.say("played", id=pi.messages("play_stream")[0]["id"])
    ended = time.monotonic()
    first.join(10)
    assert rang == [True] and time.monotonic() - ended >= 0.9
    assert _announced(pi) == ["timer_beep.wav", "words"] and brain.tts.said == ["Okay.", "Timer for five minutes."]
    assert brain.open_conversation.on_at(session.satellite.name) and not session._idle.is_set()

    # Asked for while he talks, it waits - through his pause before his turn ends, too - for the gap after the reply.
    heard.put(said(seconds=1.0, before=0, after=0))
    time.sleep(0.3)
    second, rang = _announcing(session, "Timer for ten minutes.", sound="timer_beep.wav", still_wanted=lambda: True,
                               ringing=True)
    second.join(15)
    assert rang == [True]
    assert brain.tts.said == ["Okay.", "Timer for five minutes.", "Right.", "Timer for ten minutes."]
    assert _played(pi)[-3:] == ["reply", "timer_beep.wav", "announcement"]
    assert session.conversation.heard == [("Hello.", False), ("What about Tuesday?", False)]
    _ended(session)


def test_stop_dismisses_it_without_the_wake_word(brain, connect, make_session, monkeypatch, pi_ringing):
    # He's being listened to already, so "stop" said over what rings is a turn like any other - its sound is
    # listened through, as that's the time to say it.
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: {
        "response": "Hi.", "actions": [], "success": True})
    assert brain.open_conversation.start(satellite.name) == "started"
    brain.stt.texts = ["Hello.", "Stop."]
    pi.held_sounds = {"timer_beep.wav"}
    heard = _open_microphone(pi, after=1)
    _sound_then(session, lambda: heard.put(said(seconds=0.5, before=0, after=0)))
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("listen"))
    ringing, rang = _announcing(session, "Timer for five minutes.", sound="timer_beep.wav",
                                still_wanted=lambda: "bedroom" in pi_ringing, ringing=True)
    ringing.join(10)
    # Dismissed, with its sound stopped there and then, its words never said, and the chime - and the
    # conversation goes on.
    assert rang == [False] and pi_ringing == set()
    beep = next(message["id"] for message in pi.messages("play_sound") if message["name"] == "timer_beep.wav")
    # Given up on as soon as it's dismissed, so what's sent then may still be on its way.
    assert wait_for(lambda: _stopped(pi, beep) and "success_chime.wav" in _sounds(pi))
    assert brain.tts.said == ["Hi."]
    assert brain.open_conversation.on_at(satellite.name)
    _ended(session)


def test_a_timer_which_rang_while_his_turn_was_waited_for_is_silenced_by_what_he_says(brain, connect,
                                                                                      make_session):
    # It came due in the wait for the next turn - which can last minutes - and rang in its gap, so it was heard:
    # anything said then silences it, as for an ordinary request, not only a word which dismisses it.
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    brain.stt.texts = ["Let's talk.", "What time is it?"]
    heard = _open_microphone(pi, after=1)
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("listen"), seconds=TURNS)
    # A gap, in which it comes due and rings.
    time.sleep(1.5)
    brain.clock.set_timer(60, satellite=satellite.name)
    brain.clock._tick(time.time() + 61)
    assert brain.clock.is_ringing()
    heard.put(said(seconds=0.5, before=0, after=0))
    assert wait_for(lambda: len(brain.tts.said) >= 2, seconds=TURNS)
    assert [made.text for made in brain.stt.made[:2]] == ["Let's talk.", "What time is it?"]
    assert not brain.clock.is_ringing()
    assert brain.open_conversation.on_at(satellite.name)
    _ended(session)


def test_an_announcements_own_words_are_not_taken_for_his_turn(brain, connect, make_session):
    # What's left of them reaching the open microphone would read as speech - so from as they start until just
    # after they end, nothing is listened to.
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."))
    brain.stt.texts = ["Hello."]
    # Its words, the second stream, play on until the test lets them finish.
    pi.held = {2}
    heard = _open_microphone(pi, after=1)
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("listen"))
    saying, results = _announcing(session, "Homelab: the backup failed.")
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 2, seconds=TURNS)
    # Their echo, as loud as he is.
    heard.put(said(seconds=0.5, before=0, after=0))
    time.sleep(0.5)
    pi.say("played", id=pi.messages("play_stream")[1]["id"])
    saying.join(5)
    assert results == [True]
    # Long enough for a turn to have been heard and answered.
    time.sleep(2.5)
    assert session.conversation.heard == [("Hello.", False)]
    assert all(made.finished_with is None for made in brain.stt.made[1:])
    _ended(session)


def test_his_turn_over_an_announcements_sound_is_answered_once_it_ends(brain, connect, make_session):
    # Begun in a gap, it finishes before a reply is said, so the two never talk over each other - and its words
    # wait for the next gap.
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."), Reply(say="It's sunny."))
    brain.stt.texts = ["Hello.", "What's the weather?"]
    pi.held_sounds = {"announcement_sound.wav"}
    heard = _open_microphone(pi, after=1)
    _sound_then(session, lambda: heard.put(said(seconds=0.5, before=0, after=0)))
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("listen"))
    saying, results = _announcing(session, "Homelab: the backup failed.")
    assert wait_for(lambda: len(session.conversation.heard) >= 2, seconds=TURNS)
    time.sleep(0.3)
    assert brain.tts.said == ["Okay."]
    sound = next(message["id"] for message in pi.messages("play_sound") if message["name"] == "announcement_sound.wav")
    pi.say("played", id=sound)
    saying.join(10)
    assert results == [True]
    assert brain.tts.said == ["Okay.", "It's sunny.", "Homelab: the backup failed."]
    _ended(session)


def test_a_timer_dismissed_while_its_words_wait_takes_no_gap(brain, connect, make_session):
    # Its words would only find it unwanted once they'd taken the next gap - and the wait listening again a
    # moment after them could lose the start of what he said in it.
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."), Reply(say="It's sunny."))
    brain.stt.texts = ["Hello.", "What's the weather?"]
    pi.held_sounds = {"timer_beep.wav"}
    # The reply to what he says over its sound plays on, so no gap comes.
    pi.held = {2}
    heard = _open_microphone(pi, after=1)
    _sound_then(session, lambda: heard.put(said(seconds=0.5, before=0, after=0)))
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("listen"))
    wanted = [True]
    ringing, rang = _announcing(session, "Timer for five minutes.", sound="timer_beep.wav",
                                still_wanted=lambda: wanted[0], ringing=True)
    assert wait_for(lambda: len(session.conversation.heard) >= 2, seconds=TURNS)
    beep = next(message["id"] for message in pi.messages("play_sound") if message["name"] == "timer_beep.wav")
    pi.say("played", id=beep)
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 2, seconds=TURNS)
    # Dismissed - on the phone, say - while its words wait for the gap after the reply.
    wanted[0] = False
    ringing.join(2)
    assert rang == [False]
    assert len(pi.messages("allow")) == 1 and brain.tts.said == ["Okay.", "It's sunny."]
    pi.say("played", id=pi.messages("play_stream")[1]["id"])
    _ended(session)


def test_a_routine_due_mid_conversation_is_said_in_a_gap_and_leaves_the_turn_as_it_was(brain, connect, make_session,
                                                                                         monkeypatch):
    # Not over a reply, nor taken for his turn, and a question Nova had just asked is still his to answer.
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    answers = {"Hello.": "Want it quieter?", "Say good morning.": "Good morning."}
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: {
        "response": answers[text], "actions": [], "success": True})
    assert brain.open_conversation.start(satellite.name) == "started"
    brain.stt.texts = ["Hello.", "Yes."]
    # The routine's words, the second stream, play on until the test lets them finish.
    pi.held = {2}
    heard = _open_microphone(pi, after=1)
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("listen"))
    # What a yes to that question does, as a question one of the actions asked would.
    asked = Action("set_volume", {"level": 40})
    session.conversation.asked_first = asked
    routine = threading.Thread(target=session.run_routine, args=({"name": "Morning", "steps": ["Say good morning."]},),
                               daemon=True)
    routine.start()
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 2, seconds=TURNS)
    assert brain.tts.said == ["Want it quieter?", "Good morning."]
    assert [message["kind"] for message in pi.messages("play_stream")] == ["reply", "announcement"]
    # Its echo, as loud as he is.
    heard.put(said(seconds=0.5, before=0, after=0))
    time.sleep(0.5)
    pi.say("played", id=pi.messages("play_stream")[1]["id"])
    routine.join(5)
    assert not routine.is_alive() and session.conversation.asked_first is asked
    # Long enough for a turn to have been heard and answered, had its echo been taken for one.
    time.sleep(2.5)
    assert session.volume.percent("general") == 70
    assert all(made.finished_with is None for made in brain.stt.made[1:])
    # His answer is still its answer.
    heard.put(said(seconds=0.5, before=0, after=0))
    assert wait_for(lambda: session.volume.percent("general") == 40, seconds=TURNS)
    assert brain.open_conversation.on_at(satellite.name)
    _ended(session)


def test_a_routine_never_starts_a_conversation(brain, connect, make_session):
    # Run by itself - at its time, or from the settings page - there'd be nobody to listen to and no turns to end
    # it, with the switch on, the room's other satellite kept quiet and every other refused until the brain
    # restarted. Said instead, as the routine's own words are.
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    session.run_routine({"name": "Chat", "steps": ["Let's talk."]})
    assert brain.open_conversation.satellite is None
    assert brain.tts.said == ["A routine can't start a conversation."]
    assert [message["on"] for message in pi.messages("conversation")] == []


# Music during a conversation

def _doing(conversation, text, do):
    """Has a scripted conversation do something as it hears some words - as running what they ask for does."""
    handle = conversation.handle

    def handling(heard, follow_up=False, timeline=None, typed=False):
        if heard == text:
            do()
        return handle(heard, follow_up=follow_up, timeline=timeline)

    conversation.handle = handling


def _songs():
    return [{"id": str(number), "title": f"Song {number}", "artist": "Band"} for number in range(1, 4)]


def _music_asked_for(brain, connect, make_session, *then):
    """
    A conversation at a satellite with a real Navidrome player, in which "Play some Drake." starts some, and then
    each of then - (words, what they do, given the session) - is said. Its last reply plays on until the test
    lets it finish.

    Returns:
        The session, the fake Pi and the player's speaker, once that last reply has started.
    """
    replies = [Reply(say="Okay."), Reply(say="Playing Drake.")] + [Reply(say="Sure.") for _ in then]
    session, pi = _in_a_conversation(brain, connect, make_session, *replies)
    speaker = _with_navidrome(session)
    _doing(session.conversation, "Play some Drake.", lambda: session.music_player._start(_songs()))
    for words, do in then:
        _doing(session.conversation, words, lambda do=do: do(session))
    brain.stt.texts = ["Hello.", "Play some Drake.", *[words for words, _ in then]]
    pi.answers = [said(before=0, after=2) for _ in range(1 + len(then))]
    pi.held = {len(replies)}
    running(session)
    pi.wake(said())
    assert wait_for(lambda: len(pi.messages("play_stream")) == len(replies), seconds=TURNS)
    return session, pi, speaker


def test_music_asked_for_plays_quietly_until_the_end(brain, connect, make_session):
    # Not held until the conversation's over, which could be half an hour: it plays from the reply on, at a share
    # of the music volume (0.5) - not paused for the replies after - and at all of it once it ends.
    session, pi, speaker = _music_asked_for(brain, connect, make_session, ("Thanks.", lambda session: None))
    assert wait_for(lambda: speaker.started and not speaker.started[-1].paused)
    assert speaker.started[-1].volume == pytest.approx(0.15)
    assert brain.open_conversation.on_at(session.satellite.name)
    pi.say("played", id=pi.messages("play_stream")[-1]["id"])
    _ended(session)
    assert wait_for(lambda: speaker.started[-1].volume == pytest.approx(0.5))
    assert not speaker.started[-1].paused and len(speaker.started) == 1


def test_turning_the_music_up_mid_conversation_keeps_it_at_its_share(brain, connect, make_session):
    def louder(session):
        session.actions.execute(Action("set_volume", {"category": "music", "level": 80}))

    session, pi, speaker = _music_asked_for(brain, connect, make_session, ("Turn it up.", louder))
    # What he asked for is the music's volume, which comes back once it's over.
    assert session.volume.percent("music") == 80
    assert wait_for(lambda: speaker.started[-1].volume == pytest.approx(0.24))
    pi.say("played", id=pi.messages("play_stream")[-1]["id"])
    _ended(session)
    assert wait_for(lambda: speaker.started[-1].volume == pytest.approx(0.8))


def _let_go(hold):
    """
    Whether nothing holds the music any more. Looked at under the hold's lock, as release() starts the
    resume under it too, so once this is True, wait() waits for that resume.
    """
    with hold._lock:
        return hold._holds == 0


def test_music_from_before_comes_back_when_it_ends(brain, connect, make_session):
    # Held, as for any request, through every turn - one which asked for nothing included - and let go at the end.
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."), Reply(say="Right."))
    speaker = _with_navidrome(session)
    session.music_player._start(_songs())
    assert wait_for(lambda: speaker.started and not speaker.started[0].paused)
    brain.stt.texts = ["Hello.", "What's on today?"]
    pi.answers = [said(before=0, after=2)]
    pi.held = {2}
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 2, seconds=TURNS)
    # The pause is made on the hold's own thread, which hold() doesn't wait for: waited for here, as the last
    # change the hold started, rather than taken as done by the time the replies have gone.
    session.music.wait()
    assert speaker.started[0].paused
    pi.say("played", id=pi.messages("play_stream")[1]["id"])
    _ended(session)
    # The session lets go of the music only after it's marked idle, which is all _ended waits for, so the
    # resume is waited for once it has been started - by when nothing holds the music.
    assert wait_for(lambda: _let_go(session.music), seconds=TURNS)
    session.music.wait()
    assert not speaker.started[0].paused
    assert speaker.started[0].volume == pytest.approx(0.5) and len(speaker.started) == 1


class SpotifyLike:
    """
    Stands in for Spotify as the music hold and the actions use it: what's asked for plays at once, whatever holds
    the music, at the Connect device's own volume - which Nova doesn't turn down - and hold_for_speech keeps it
    for resume_after_speech.
    """

    name = "Spotify"
    needs_internet = False

    def __init__(self):
        self.playing = False
        self.paused_for_speech = False
        self.played = []

    def play(self, query=None, search_type=None):
        self.played.append(query)
        self.playing, self.paused_for_speech = True, False
        return {"success": True, "message": f"Playing {query}"}

    def pause_for_speech(self):
        if self.playing:
            self.playing, self.paused_for_speech = False, True

    def resume_after_speech(self):
        if self.paused_for_speech:
            self.playing, self.paused_for_speech = True, False

    def hold_for_speech(self):
        self.playing, self.paused_for_speech = False, True
        return True

    def cancel_resume(self):
        self.paused_for_speech = False

    def was_playing(self):
        return self.paused_for_speech

    def close(self):
        pass


@pytest.mark.parametrize("ended", ["that's all", "the quiet spell"])
def test_music_asked_for_on_spotify_waits_for_the_end_of_the_conversation(brain, connect, make_session, monkeypatch,
                                                                          ended):
    # Its volume isn't Nova's to turn down, nor is its sound taken out of what the microphone hears - so it's kept
    # paused until the conversation's over, however it ends, and Nova says so rather than "Playing Drake".
    brain.open_conversation = OpenConversation(lambda: {"enabled": True,
                                                        "idle_minutes": 0.05 if ended == "the quiet spell" else 5})
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    player = SpotifyLike()
    session.music_player = session.actions.music = player
    session.music = music.MusicHold(player)
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: {
        "response": "Okay.", "success": True,
        "actions": [Action("play_music", {"query": "Drake"})] if text == "Play some Drake." else []})
    assert brain.open_conversation.start(satellite.name) == "started"
    brain.stt.texts = ["Hello.", "Play some Drake.", "That's all."]
    pi.answers = [said(before=0, after=2)] * (2 if ended == "that's all" else 1)
    # The reply to "Play some Drake." plays on until the test lets it finish.
    pi.held = {2}
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 2, seconds=TURNS)
    assert brain.tts.said[-1] == "I'll play it when we're done."
    assert player.played == ["Drake"] and not player.playing
    assert brain.open_conversation.on_at(satellite.name)
    pi.say("played", id=pi.messages("play_stream")[1]["id"])
    assert wait_for(lambda: session._idle.is_set(), seconds=TURNS)
    assert brain.open_conversation.satellite is None
    assert wait_for(lambda: player.playing)


def test_every_session_of_the_room_is_let_go_whatever_became_of_a_player_let_play(brain, connect, make_session):
    # One of them having another player by the end - switched to Spotify, say - left the rest held for good.
    held = []
    pc = make_session(connect("pc")[0])
    _noting_holds(held, ("pc", pc))
    brain.room_sessions = lambda name: [pc]
    session, pi, speaker = _music_asked_for(brain, connect, make_session, ("Thanks.", lambda session: None))
    assert wait_for(lambda: speaker.started and not speaker.started[-1].paused)
    session.music_player = SimpleNamespace(close=lambda: None)
    pi.say("played", id=pi.messages("play_stream")[-1]["id"])
    _ended(session)
    assert held == [("hold", "pc"), ("release", "pc")]
    # The player it let play plays at all of its volume again.
    assert speaker.started[-1].volume == pytest.approx(0.5)


# Cutting in on a reply

# The conversation's second reply, which these tests talk over.
TODAY = "Today, you've got lunch, then the gym."


def _over_a_reply(brain, connect, make_session, *texts, ready=True, setup=None):
    """
    A conversation under way at a satellite whose echo canceller is ready, unless ready is False: "Hello." woke
    it, "What's on today?" is its first open turn, and its reply - TODAY, the second - plays on until the test
    lets it finish, with "Tuesday's clear." the reply after. Speech-to-text hears the texts given after those
    two. setup, if given, is called with the session before it runs.
    """
    # The satellite is a Pi, where the voice cuts in only with it set to anywhere - unless the test says otherwise.
    brain.config.data.setdefault("conversation", {"talk_over": "voice"})
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Okay."), Reply(say=TODAY),
                                     Reply(say="Tuesday's clear."))
    session.satellite.echo_ready = ready
    if setup is not None:
        setup(session)
    brain.stt.texts = ["Hello.", "What's on today?", *texts]
    pi.answers = [said(before=0, after=2)]
    pi.held = {2}
    running(session)
    pi.wake(said())
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 2, seconds=TURNS)
    return session, pi


def _open_microphone(pi, after=2, talking=None):
    """
    Has the satellite send what its open microphone hears, into whichever listen is the brain's, from once
    the brain has asked it to listen `after` times: quiet without end, and whatever the test puts in the
    queue returned, in its place, as it comes. While talking, an Event, is set, what it hears between is a
    voice which goes on, rather than quiet.
    """
    heard = queue.Queue()

    def send():
        try:
            wait_for(lambda: len(pi.messages("listen")) >= after, seconds=TURNS)
            while True:
                try:
                    pi.send_audio(heard.get_nowait())
                except queue.Empty:
                    pi.send_audio(np.full(800, 8000 if talking is not None and talking.is_set() else 0, np.int16))
                    time.sleep(0.05)
        except (OSError, ValueError):
            pass
    threading.Thread(target=send, daemon=True).start()
    return heard


def _fades(pi, playback):
    """What a playback's volume was faded to, in order, each with how long its fade took."""
    return [(round(message["volume"], 3), message.get("fade")) for message in pi.messages("set_playback")
            if message["id"] == playback]


def _stopped(pi, playback):
    return any(message.get("id") == playback for message in pi.messages("stop"))


def _listens_and_replies(pi):
    """The order the brain asked the satellite to listen, and started each reply."""
    return [message["type"] for message, _ in pi.received if message["type"] in ("listen", "play_stream")]


def _turns_logged():
    with open(os.path.join(paths.LOGS_DIR, "latency.jsonl")) as log:
        return [json.loads(line) for line in log]


def test_a_voice_dips_the_reply_and_words_stop_it(brain, connect, make_session):
    session, pi = _over_a_reply(brain, connect, make_session, "Hang on, what about Tuesday?",
                                "Hang on, what about Tuesday?")
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    # His voice, from a frame's edge almost a second into the reply, for a second.
    heard.put(said(seconds=1.0, before=0.96, after=0))
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    # Down to the dip level of its volume (0.7) at once, then stopped.
    assert _fades(pi, reply) == [(0.21, 0.05)] and _stopped(pi, reply)
    # His words are his next turn, said over a reply, in the listen the reply was heard over - no other asked for.
    assert session.conversation.heard[2] == ("Hang on, what about Tuesday?", False)
    # The turn after it may have begun by now: the satellite finishes the third reply as soon as it has it all.
    assert session.conversation.started[:3] == [False, False, True]
    assert _listens_and_replies(pi)[:6] == ["play_stream", "listen", "listen", "play_stream", "listen",
                                            "play_stream"]
    # Its recording starts half a second before his voice began - by the frame it was heard in - so his first
    # word is in it, whole.
    recording = brain.stt.made[3].finished_with
    began = np.flatnonzero(recording)[0]
    assert 8000 <= began < 8000 + FRAME and (recording[began:began + RATE] > 0).all()
    _ended(session)


def test_a_cough_dips_it_and_it_carries_on(brain, connect, make_session):
    session, pi = _over_a_reply(brain, connect, make_session, "", "And Tuesday?")
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    heard.put(said(seconds=0.3, before=0.5, after=0))
    # Down, and back up once no words have come - with speech-to-text let go of.
    assert wait_for(lambda: len(_fades(pi, reply)) == 2)
    assert _fades(pi, reply) == [(0.21, 0.05), (0.7, 0.05)] and brain.stt.made[2].settled
    time.sleep(0.2)
    pi.say("played", id=reply)
    # Played to the end, and the next turn hears what he says after it in the same listen.
    heard.put(said(seconds=0.5, before=0, after=0))
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    assert not _stopped(pi, reply)
    assert session.conversation.heard[2] == ("And Tuesday?", False)
    # The turn after it may have begun by now: the satellite finishes the third reply as soon as it has it all.
    assert session.conversation.started[:3] == [False, False, False]
    assert _listens_and_replies(pi)[:6] == ["play_stream", "listen", "listen", "play_stream", "listen",
                                            "play_stream"]
    # The dip which came back is counted, with no cut-in, in the timings of the turn whose reply it was.
    assert wait_for(lambda: any("dips_back" in turn for turn in _turns_logged()))
    turn = next(turn for turn in _turns_logged() if "dips_back" in turn)
    assert turn["dips_back"] == 1 and "cut_in" not in turn and "talked_over" not in turn
    _ended(session)


def test_nova_hearing_its_own_reply_doesnt_stop_it(brain, connect, make_session):
    # What got past the echo canceller, heard as a run of the reply's own words.
    session, pi = _over_a_reply(brain, connect, make_session, "you've got lunch then the gym")
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    heard.put(said(seconds=0.5, before=0.5, after=0))
    assert wait_for(lambda: len(_fades(pi, reply)) == 2)
    assert _fades(pi, reply) == [(0.21, 0.05), (0.7, 0.05)]
    assert not _stopped(pi, reply) and len(session.conversation.heard) == 2
    pi.say("played", id=reply)
    _ended(session)


def test_a_press_cuts_in(brain, connect, make_session):
    session, pi = _over_a_reply(brain, connect, make_session, "What about Tuesday?")
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    assert wait_for(lambda: len(pi.messages("listen")) >= 2, seconds=TURNS)
    # The satellite has stopped the reply itself, and played its press sound.
    pi.say("cut_in", recording=pi.messages("listen")[1]["recording"])
    assert wait_for(lambda: _stopped(pi, reply))
    heard.put(said(seconds=0.5, before=0.2, after=0))
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    # His turn begins there and then, in the same listen, said over a reply - with nothing for speech-to-text
    # to hear over the reply first.
    assert session.conversation.heard[2] == ("What about Tuesday?", False)
    # The turn after it may have begun by now: the satellite finishes the third reply as soon as it has it all.
    assert session.conversation.started[:3] == [False, False, True]
    # A turn begun on a press, as one woken by a press is.
    assert session.conversation.pressed[2] is True
    assert brain.stt.made[2].finished_with is not None
    assert _listens_and_replies(pi)[:6] == ["play_stream", "listen", "listen", "play_stream", "listen",
                                            "play_stream"]
    assert wait_for(lambda: any(turn.get("cut_in") == "press" for turn in _turns_logged()))
    _ended(session)


def test_hey_nova_over_a_reply_stops_it_and_is_taken_off_the_turn(brain, connect, make_session):
    session, pi = _over_a_reply(brain, connect, make_session, "Hey Nova, what about Tuesday",
                                "Hey Nova, what about Tuesday")
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    heard.put(said(seconds=1.0, before=0.5, after=0))
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    assert _stopped(pi, reply)
    assert session.conversation.heard[2] == ("What about Tuesday", False)
    _ended(session)


def _only_the_wake_word_cuts_in(session, pi, then):
    """
    Checks nothing is listened to while the second reply plays, and that the wake word said over it still
    stops it - and that once `then` has been called, as it plays, the reply after is listened over (as the
    rest of the second is, from then until the wake word).
    """
    reply = pi.messages("play_stream")[1]["id"]
    time.sleep(0.3)
    assert len(pi.messages("listen")) == 1
    then()
    # The reply after plays on until it's let go, so only a listen over it is asked for while it does.
    pi.held = {2, 3}
    pi.wake(said(), talked_over=True)
    assert wait_for(lambda: _stopped(pi, reply))
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    assert session.conversation.heard[2] == ("What about Tuesday?", False)
    assert session.conversation.started == [False, False, True]
    assert wait_for(lambda: len(pi.messages("listen")) >= 2, seconds=TURNS)
    assert _listens_and_replies(pi)[-2:] == ["listen", "play_stream"]
    pi.say("played", id=pi.messages("play_stream")[2]["id"])
    _ended(session)


def test_no_voice_cut_in_until_the_echo_canceller_is_ready(brain, connect, make_session):
    session, pi = _over_a_reply(brain, connect, make_session, "What about Tuesday?", ready=False)
    _only_the_wake_word_cuts_in(session, pi, then=lambda: setattr(session.satellite, "echo_ready", True))


def test_no_voice_cut_in_while_something_else_plays_in_the_room(brain, connect, make_session):
    # What makes the satellite's wake word harder to set off: a film's dialogue mustn't stop a reply either.
    brain.media = _playing(("media_player.bedroom_tv", "Bedroom TV", "Bedroom", "devtv", None))
    brain.connected_sessions = lambda: []
    made = make_session

    def in_the_bedroom(satellite=None):
        return _in_room(made(satellite), "Bedroom", "devbedroom")

    session, pi = _over_a_reply(brain, connect, in_the_bedroom, "What about Tuesday?")
    assert session.playing_here() == ["Bedroom TV"]
    _only_the_wake_word_cuts_in(session, pi, then=lambda: setattr(brain, "media", _playing()))


def test_by_default_only_the_wake_word_cuts_in_at_a_pi(brain, connect, make_session):
    # At a loudspeaker beside its microphone Nova's own voice drowns the user's, so a reply would dip at once and
    # stay dipped - unless the voice is set to cut in anywhere.
    brain.config.data["conversation"] = {}
    session, pi = _over_a_reply(brain, connect, make_session, "What about Tuesday?")
    _only_the_wake_word_cuts_in(session, pi,
                                then=lambda: brain.config.data.update(conversation={"talk_over": "voice"}))


def _a_computers(unheard):
    """A setup for _over_a_reply: the satellite is a computer's, its microphone hearing its speaker or not."""
    def setup(session):
        session.satellite.push_to_talk = True
        session.satellite.echo_unheard = unheard
    return setup


def test_by_default_the_voice_cuts_in_at_a_computer_whose_microphone_doesnt_hear_its_speaker(brain, connect,
                                                                                            make_session):
    brain.config.data["conversation"] = {}
    session, pi = _over_a_reply(brain, connect, make_session, "Hang on, what about Tuesday?",
                                "Hang on, what about Tuesday?", setup=_a_computers(unheard=True))
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    heard.put(said(seconds=1.0, before=0.96, after=0))
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    assert _fades(pi, reply) == [(0.21, 0.05)] and _stopped(pi, reply)
    assert session.conversation.heard[2] == ("Hang on, what about Tuesday?", False)
    _ended(session)


def test_by_default_the_voice_doesnt_cut_in_at_a_computer_playing_aloud(brain, connect, make_session):
    # At the PC's speakers on 26 and 27 Nov, what the echo canceller left of Nova's voice was heard as words
    # which weren't the reply's, so replies stopped themselves and were answered as his. Headphones on, it does.
    brain.config.data["conversation"] = {}
    session, pi = _over_a_reply(brain, connect, make_session, "What about Tuesday?", setup=_a_computers(unheard=False))
    _only_the_wake_word_cuts_in(session, pi, then=lambda: setattr(session.satellite, "echo_unheard", True))


def test_set_to_the_voice_it_cuts_in_at_a_computer_playing_aloud_too(brain, connect, make_session):
    brain.config.data["conversation"] = {"talk_over": "voice"}
    session, pi = _over_a_reply(brain, connect, make_session, "Hang on, what about Tuesday?",
                                "Hang on, what about Tuesday?", setup=_a_computers(unheard=False))
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    heard.put(said(seconds=1.0, before=0.96, after=0))
    assert wait_for(lambda: _stopped(pi, reply), seconds=TURNS)
    _ended(session)


def test_a_microphone_found_to_hear_the_speaker_part_way_through_a_reply_is_listened_to_no_more(brain, connect,
                                                                                               make_session):
    # Headphones swapped for the speakers since the last conversation: the canceller finds it some seconds into
    # the first reply, which had dipped for Nova's own voice.
    brain.config.data["conversation"] = {}
    session, pi = _over_a_reply(brain, connect, make_session, "", setup=_a_computers(unheard=True))
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    heard.put(said(seconds=0.3, before=0.5, after=0))
    assert wait_for(lambda: _fades(pi, reply))
    session.satellite.echo_unheard = False
    # The listen over it is stopped, and the reply comes back up and is said to its end.
    recording = pi.messages("listen")[1]["recording"]
    assert wait_for(lambda: any(message.get("recording") == recording for message in pi.messages("stop_listening")))
    assert wait_for(lambda: len(_fades(pi, reply)) == 2) and _fades(pi, reply)[1] == (0.7, 0.05)
    time.sleep(0.2)
    assert not _stopped(pi, reply)
    pi.say("played", id=reply)
    # The conversation goes on: the next turn is listened for once the reply has ended.
    assert wait_for(lambda: len(pi.messages("listen")) >= 3, seconds=TURNS)
    _ended(session)


def test_a_reply_begun_before_the_voice_could_cut_in_is_listened_over_once_it_can(brain, connect, make_session):
    # Headphones are found some seconds into the first reply played through them. On 28 November the rest of a
    # reply which had started before then couldn't be talked over, however long it went on.
    brain.config.data["conversation"] = {}
    session, pi = _over_a_reply(brain, connect, make_session, "Hang on, what about Tuesday?",
                                "Hang on, what about Tuesday?", setup=_a_computers(unheard=False))
    reply = pi.messages("play_stream")[1]["id"]
    time.sleep(0.3)
    assert len(pi.messages("listen")) == 1
    session.satellite.echo_unheard = True
    # Listened over from then, in a listen of its own, which his turn goes on in.
    heard = _open_microphone(pi)
    heard.put(said(seconds=1.0, before=0.96, after=0))
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    assert _fades(pi, reply) == [(0.21, 0.05)] and _stopped(pi, reply)
    assert session.conversation.heard[2] == ("Hang on, what about Tuesday?", False)
    # The turn after it may have begun by now: the satellite finishes the third reply as soon as it has it all.
    assert session.conversation.started[:3] == [False, False, True]
    assert _listens_and_replies(pi)[:6] == ["play_stream", "listen", "play_stream", "listen", "listen",
                                            "play_stream"]
    assert wait_for(lambda: any(turn.get("cut_in") == "voice" for turn in _turns_logged()))
    _ended(session)


def test_a_reply_no_longer_listened_over_is_again_once_the_voice_cuts_in_again(brain, connect, make_session):
    # Headphones only remembered, and a match between his voice and Nova's took them for a loudspeaker: found
    # again a few seconds later, the rest of the same reply is listened over as before.
    brain.config.data["conversation"] = {}
    session, pi = _over_a_reply(brain, connect, make_session, "Hang on, what about Tuesday?",
                                "Hang on, what about Tuesday?", setup=_a_computers(unheard=True))
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    assert wait_for(lambda: len(pi.messages("listen")) >= 2, seconds=TURNS)
    session.satellite.echo_unheard = False
    recording = pi.messages("listen")[1]["recording"]
    assert wait_for(lambda: any(message.get("recording") == recording for message in pi.messages("stop_listening")))
    time.sleep(0.2)
    assert len(pi.messages("listen")) == 2
    session.satellite.echo_unheard = True
    assert wait_for(lambda: len(pi.messages("listen")) >= 3)
    heard.put(said(seconds=1.0, before=0.96, after=0))
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    assert _fades(pi, reply) == [(0.21, 0.05)] and _stopped(pi, reply)
    assert session.conversation.heard[2] == ("Hang on, what about Tuesday?", False)
    _ended(session)


def test_a_question_asked_first_goes_when_the_conversation_ends(brain, connect, make_session):
    # "Shut down the PC?" asked in its last turn: nothing said once it's over may answer it.
    session, pi = _in_a_conversation(brain, connect, make_session)
    session._play_sound = lambda *args, **kwargs: None
    session._conversing = True
    session.conversation.asked_first = Action("press_pc_button", {"action": "off"})
    brain.open_conversation.end("said", satellite=session.satellite.name)
    assert session._conversation_goes_on() is False
    assert session.conversation.asked_first is None


def test_talk_over_set_to_the_wake_word_or_a_press(brain, connect, make_session):
    brain.config.data["conversation"] = {"talk_over": "wake_word_or_press"}
    session, pi = _over_a_reply(brain, connect, make_session, "What about Tuesday?")
    # Read as each reply starts, so a change on the settings page is used from the next.
    _only_the_wake_word_cuts_in(session, pi,
                                then=lambda: brain.config.data.update(conversation={"talk_over": "voice"}))


@pytest.mark.parametrize("pressed", [False, True])
def test_a_turn_begun_over_a_reply_by_the_wake_word_or_a_press_has_the_conversations_patience(
        brain, connect, make_session, monkeypatch, pressed):
    # With no voice cut-in - before the PC's echo canceller is ready, say - the wake word or a press over a reply
    # starts the next turn as a request, from the moment before it. It's still a turn of the conversation, which
    # the brain's recorder is given the conversation's pause and longest turn for, and whose feed keeps as much as
    # the longest turn, though it isn't open. That the satellite doesn't cut it off at its own cap is
    # test_satellite.py's.
    given, feeds = [], []
    real = session_module.record_until_silence

    def recording(*args, **kwargs):
        given.append(kwargs)
        feeds.append(args[0])
        return real(*args, **kwargs)

    monkeypatch.setattr(session_module, "record_until_silence", recording)
    brain.config.data["thresholds"] = {"press_no_words_seconds": 1.0}
    session, pi = _over_a_reply(brain, connect, make_session, "What about Tuesday?", ready=False)
    pi.wake(said(after=2), talked_over=True, pressed=pressed)
    assert wait_for(lambda: len(session.conversation.heard) >= 3, seconds=TURNS)
    assert session.conversation.heard[2] == ("What about Tuesday?", False)
    turn = given[2]
    assert (turn["silence_duration"], turn["timeout"], turn["no_words_after"]) == (1.5, 90, 1.5)
    assert not feeds[2].open
    # The rest as for any wake word: as long to start, and the moment before it kept but not listened to.
    assert (turn["speech_timeout"], turn["keep_before"], turn.get("open_wait")) == (3.0, 0.3, None)
    _ended(session)


def test_outside_a_conversation_nothing_listens_during_a_reply(brain, connect, make_session):
    brain.config.data["conversation"] = {"talk_over": "voice"}
    brain.open_conversation = OpenConversation(lambda: {"enabled": True})
    satellite, pi = connect(conversations=True)
    satellite.echo_ready = True
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say=TODAY), Reply(say="Okay."), Reply(say=TODAY))
    brain.stt.texts = ["What's on today?", "Hello.", "What's on today?"]
    pi.held = {1, 3}
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("play_stream"))
    time.sleep(0.3)
    # Only the wake word or a press stops it, as ever.
    assert pi.messages("listen") == []
    pi.say("played", id=pi.messages("play_stream")[0]["id"])
    assert wait_for(lambda: session._idle.is_set())
    assert pi.messages("listen") == []

    # The same satellite, once a conversation is under way there, listens over its replies.
    brain.open_conversation.start(satellite.name)
    pi.answers = [said(before=0, after=2)]
    pi.wake(said())
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    assert wait_for(lambda: len(pi.messages("listen")) >= 2, seconds=TURNS)
    assert _listens_and_replies(pi)[-2:] == ["listen", "play_stream"]
    pi.say("played", id=pi.messages("play_stream")[2]["id"])
    _ended(session)


def test_nemotron_only_hears_once_a_voice_has(brain, connect, make_session):
    session, pi = _over_a_reply(brain, connect, make_session, "Hang on.", "Hang on.")
    heard = _open_microphone(pi)
    assert wait_for(lambda: len(pi.messages("listen")) >= 2, seconds=TURNS)
    # A second of the reply with only quiet heard over it: nothing for speech-to-text, though the session is
    # getting on all the while.
    moved_at = session.moved_at
    time.sleep(1.0)
    assert len(brain.stt.made) == 2 and session.moved_at > moved_at
    # Then a voice - which speech-to-text is given from half a second before it began.
    heard.put(said(seconds=0.5, before=0.96, after=0))
    assert wait_for(lambda: len(brain.stt.made) >= 3 and brain.stt.made[2].added)
    first = brain.stt.made[2].added[0]
    pre_roll = round(session_module.CUT_IN_PRE_ROLL * RATE)
    assert pre_roll <= np.flatnonzero(first)[0] < pre_roll + FRAME
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    _ended(session)


def test_a_cut_in_reply_is_marked_cut_short(brain, connect, make_session):
    # As a reply the wake word stops is: so his turn is taken as said over a reply, and the timings say so.
    session, pi = _over_a_reply(brain, connect, make_session, "Stop.", "Stop.")
    heard = _open_microphone(pi)
    heard.put(said(seconds=0.5, before=0.5, after=0))
    assert wait_for(lambda: len(session.conversation.heard) >= 3, seconds=TURNS)
    assert session.conversation.started[2] is True
    assert wait_for(lambda: any(turn.get("cut_in") for turn in _turns_logged()))
    turn = next(turn for turn in _turns_logged() if turn.get("cut_in"))
    assert (turn["cut_in"], turn["talked_over"], turn["dips_back"]) == ("voice", True, 0)
    _ended(session)


def test_the_replys_own_words_are_taken_off_the_turn_which_cut_in(brain, connect, make_session):
    # Where the microphone hears the speaker, the turn starts with what the reply was saying (26 Nov).
    session, pi = _over_a_reply(brain, connect, make_session, "What about",
                                "Today, you've got lunch. What about Tuesday?")
    heard = _open_microphone(pi)
    heard.put(said(seconds=0.5, before=0.5, after=0))
    assert wait_for(lambda: len(session.conversation.heard) >= 3, seconds=TURNS)
    assert session.conversation.heard[2][0] == "What about Tuesday?"
    _ended(session)


def test_with_headphones_on_the_replys_words_at_the_start_of_a_turn_are_his_own(brain, connect, make_session):
    # Nothing of the reply is in the microphone there, so repeating it back is what he said.
    brain.config.data["conversation"] = {}
    session, pi = _over_a_reply(brain, connect, make_session, "What about",
                                "Today, you've got lunch. What about Tuesday?", setup=_a_computers(unheard=True))
    heard = _open_microphone(pi)
    heard.put(said(seconds=0.5, before=0.5, after=0))
    assert wait_for(lambda: len(session.conversation.heard) >= 3, seconds=TURNS)
    assert session.conversation.heard[2][0] == "Today, you've got lunch. What about Tuesday?"
    _ended(session)


def test_ended_while_a_reply_is_listened_over_stops_the_listen_and_the_reply_finishes(brain, connect,
                                                                                    make_session):
    session, pi = _over_a_reply(brain, connect, make_session, "")
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    heard.put(said(seconds=0.3, before=0.5, after=0))
    assert wait_for(lambda: _fades(pi, reply))
    session.end_conversation("switch")
    # The listen over it is stopped there and then, and the reply comes back up and is said to its end.
    recording = pi.messages("listen")[1]["recording"]
    assert wait_for(lambda: any(message.get("recording") == recording for message in pi.messages("stop_listening")))
    assert wait_for(lambda: len(_fades(pi, reply)) == 2) and _fades(pi, reply)[1] == (0.7, 0.05)
    time.sleep(0.2)
    assert not _stopped(pi, reply) and not session._idle.is_set()
    pi.say("played", id=reply)
    # Nothing more is listened for.
    assert wait_for(lambda: session._idle.is_set())
    assert len(pi.messages("listen")) == 2 and len(session.conversation.heard) == 2
    assert [message["on"] for message in pi.messages("conversation")] == [True, False]


def test_a_wake_word_over_a_reply_listened_over_still_stops_it(brain, connect, make_session):
    session, pi = _over_a_reply(brain, connect, make_session, "What about Tuesday?")
    reply = pi.messages("play_stream")[1]["id"]
    assert wait_for(lambda: len(pi.messages("listen")) >= 2, seconds=TURNS)
    # From a satellite which can still hear its wake word while it sends what it hears.
    pi.wake(said(), talked_over=True)
    assert wait_for(lambda: _stopped(pi, reply))
    assert wait_for(lambda: len(session.conversation.heard) >= 3, seconds=TURNS)
    assert session.conversation.heard[2] == ("What about Tuesday?", False)
    # The turn after it may have begun by now: the satellite finishes the third reply as soon as it has it all.
    assert session.conversation.started[:3] == [False, False, True]
    _ended(session)


class _LateWords(FakeTranscription):
    """Speech-to-text whose words only come once it has heard the last of what it was given, as a short word's can."""

    def words(self):
        return ""


def test_a_voice_still_going_as_the_reply_ends_starts_the_next_turn(brain, connect, make_session):
    # His words, still to be heard as the reply ends - so it stays dipped and carries on to its end.
    session, pi = _over_a_reply(brain, connect, make_session, _LateWords("Hang on"), "Hang on, and Tuesday?")
    talking = threading.Event()
    heard = _open_microphone(pi, talking=talking)
    reply = pi.messages("play_stream")[1]["id"]
    heard.put(said(seconds=1.0, before=0.96, after=0))
    # And he talks on until the next turn has begun. A second of his voice, sent at once and then quiet,
    # left the reply's end to race the second of quiet after a voice which has his words judged: lost on a
    # busy machine, they were judged while the reply still played, and stopped it. Now his voice can't end
    # before the reply has.
    talking.set()
    assert wait_for(lambda: _fades(pi, reply))
    pi.say("played", id=reply)
    assert wait_for(lambda: len(brain.stt.made) >= 4, seconds=TURNS)
    talking.clear()
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    # Never stopped, nor brought back up once it had finished.
    assert not _stopped(pi, reply) and _fades(pi, reply) == [(0.21, 0.05)]
    # The next turn is in the same listen, from half a second before his voice began, so all of it is heard.
    assert session.conversation.heard[2] == ("Hang on, and Tuesday?", False)
    # The turn after it may have begun by now: the satellite finishes the third reply as soon as it has it all.
    assert session.conversation.started[:3] == [False, False, False]
    recording = brain.stt.made[3].finished_with
    began = np.flatnonzero(recording)[0]
    assert 8000 <= began < 8000 + FRAME and (recording[began:began + RATE] > 0).all()
    _ended(session)


@pytest.mark.parametrize("over", ["Yeah", "you've got lunch then the gym"])
def test_listening_noises_or_novas_own_echo_as_the_reply_ends_arent_the_next_turn(brain, connect, make_session,
                                                                                  over):
    # "Yeah" only says he's listening, and a run of the reply's own words is its echo: either keeps the reply
    # dipped to its end, and neither is anything he said to it.
    session, pi = _over_a_reply(brain, connect, make_session, over, "And Tuesday?")
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    heard.put(said(seconds=1.0, before=0.5, after=0))
    assert wait_for(lambda: _fades(pi, reply))
    time.sleep(0.3)
    pi.say("played", id=reply)
    # What he says after the reply, quieter than what was heard over it.
    heard.put(np.full(round(0.5 * RATE), 4000, np.int16))
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    assert session.conversation.heard[2] == ("And Tuesday?", False)
    # The next turn starts where the reply ended, so none of what was heard over it is in it.
    recording = brain.stt.made[3].finished_with
    assert recording.max() == np.float32(4000 / 32768.0)
    _ended(session)


def test_something_typed_while_a_reply_is_listened_over_is_the_turn_after_it(brain, connect, make_session):
    session, pi = _over_a_reply(brain, connect, make_session)
    _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    assert wait_for(lambda: len(pi.messages("listen")) >= 2, seconds=TURNS)
    session.ask("And then?")
    pi.say("played", id=reply)
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    assert session.conversation.heard[2] == ("And then?", False)
    # The listen the reply was heard over isn't left sending what the satellite hears.
    recording = pi.messages("listen")[1]["recording"]
    assert any(message.get("recording") == recording for message in pi.messages("stop_listening"))
    _ended(session)


class _BreaksOnSpeech(LoudnessDetector):
    """Hears speech by how loud it is, then raises at its sixth frame of it - once a reply has dipped."""

    def __init__(self):
        super().__init__()
        self.speech = 0

    def speech_probability(self, frame):
        heard = super().speech_probability(frame)
        self.speech += heard > 0
        if self.speech > 5:
            raise RuntimeError("the model failed")
        return heard


def test_a_failure_hearing_over_a_reply_lets_it_finish_at_full_volume(brain, connect, make_session, caplog):
    # Rather than the reply playing on, dipped, under an apology, with its listen never let go of.
    session, pi = _over_a_reply(brain, connect, make_session, "",
                                setup=lambda session: setattr(session, "_cut_in_detector", _BreaksOnSpeech()))
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    heard.put(said(seconds=1.0, before=0.5, after=0))
    assert wait_for(lambda: len(_fades(pi, reply)) == 2)
    assert _fades(pi, reply) == [(0.21, 0.05), (0.7, 0.05)]
    recording = pi.messages("listen")[1]["recording"]
    assert wait_for(lambda: any(message.get("recording") == recording for message in pi.messages("stop_listening")))
    time.sleep(0.2)
    assert not _stopped(pi, reply) and brain.tts.said == ["Okay.", TODAY]
    pi.say("played", id=reply)
    # The conversation goes on, with the one listen of its next turn - nothing said, and nothing left open.
    assert wait_for(lambda: len(pi.messages("listen")) >= 3, seconds=TURNS)
    time.sleep(0.3)
    assert len(pi.messages("listen")) == 3 and brain.tts.said == ["Okay.", TODAY]
    third = pi.messages("listen")[2]["recording"]
    assert not any(message.get("recording") == third for message in pi.messages("stop_listening"))
    assert "RuntimeError" in caplog.text and "the model failed" not in caplog.text
    _ended(session)


def test_a_detector_which_cant_be_loaded_lets_the_reply_finish(brain, connect, make_session, monkeypatch):
    # The second detector, for hearing over a reply, loaded as the first reply in a conversation is said: one
    # which fails is gone wrong as anything else there is, rather than the reply playing on under an apology.
    def unloadable(session):
        def broken(config):
            raise RuntimeError("no model")
        monkeypatch.setattr(session_module, "make_detector", broken)

    session, pi = _over_a_reply(brain, connect, make_session, setup=unloadable)
    reply = pi.messages("play_stream")[1]["id"]
    time.sleep(0.3)
    assert not _stopped(pi, reply) and brain.tts.said == ["Okay.", TODAY]
    pi.say("played", id=reply)
    # The conversation goes on, with a listen of its own for the next turn.
    assert wait_for(lambda: len(pi.messages("listen")) >= 3, seconds=TURNS)
    assert brain.tts.said == ["Okay.", TODAY] and brain.open_conversation.on_at(session.satellite.name)
    _ended(session)


class _NotingCancel(FakeTranscription):
    """Speech-to-text which notes, in order, when it's let go of."""

    def __init__(self, text, order):
        super().__init__(text)
        self.order = order

    def cancel(self):
        self.order.append("cancel")
        super().cancel()


def test_words_stop_the_reply_before_speech_to_text_is_let_go_of(brain, connect, make_session):
    # Letting it go waits for Nemotron to finish what it has, which the reply mustn't be said over him for.
    order = []

    def noting_stops(session):
        play_stream = session.speaker.play_stream

        def playing(*args, **kwargs):
            playback = play_stream(*args, **kwargs)
            stop = playback.stop
            playback.stop = lambda: order.append("stop") or stop()
            return playback
        session.speaker.play_stream = playing

    session, pi = _over_a_reply(brain, connect, make_session, _NotingCancel("Hang on, what about Tuesday?", order),
                                "Hang on, what about Tuesday?", setup=noting_stops)
    heard = _open_microphone(pi)
    heard.put(said(seconds=1.0, before=0.5, after=0))
    assert wait_for(lambda: "cancel" in order, seconds=TURNS)
    assert "stop" in order and order.index("stop") < order.index("cancel")
    _ended(session)


class _SlowWakes(queue.Queue):
    """The satellite's wakes, each arriving a moment after the listen it ends - as RemoteSatellite._woken has it."""

    def put(self, item, block=True, timeout=None):
        time.sleep(0.02)
        super().put(item, block, timeout)


def test_a_wake_word_while_the_reply_is_dipped_doesnt_bring_it_back_up(brain, connect, make_session):
    session, pi = _over_a_reply(brain, connect, make_session, "", "What about Tuesday?",
                                setup=lambda session: setattr(session.satellite, "wakes", _SlowWakes()))
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    heard.put(said(seconds=0.3, before=0.5, after=0))
    assert wait_for(lambda: _fades(pi, reply))
    pi.wake(said(), talked_over=True)
    assert wait_for(lambda: _stopped(pi, reply))
    time.sleep(0.2)
    # Stopped where it was, not swelling back up first.
    assert _fades(pi, reply) == [(0.21, 0.05)]
    assert wait_for(lambda: len(session.conversation.heard) >= 3, seconds=TURNS)
    assert session.conversation.heard[2] == ("What about Tuesday?", False)
    # The turn after it may have begun by now.
    assert session.conversation.started[:3] == [False, False, True]
    _ended(session)


def test_a_short_word_heard_only_once_the_voice_has_stopped_stops_the_reply(brain, connect, make_session):
    # Nemotron's words come a moment behind the audio, and the last of a short "wait" only once it has heard the
    # quiet after - by which time the reply would be coming back up.
    session, pi = _over_a_reply(brain, connect, make_session, _LateWords("Wait."), "Wait.")
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    heard.put(said(seconds=0.3, before=0.96, after=0))
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    assert _stopped(pi, reply) and _fades(pi, reply) == [(0.21, 0.05)]
    assert brain.stt.made[2].settled
    assert session.conversation.heard[2] == ("Wait.", False)
    # The turn after it may have begun by now.
    assert session.conversation.started[:3] == [False, False, True]
    # His turn, from half a second before the word.
    recording = brain.stt.made[3].finished_with
    assert 8000 <= np.flatnonzero(recording)[0] < 8000 + FRAME
    _ended(session)


def test_a_listen_which_stalls_over_a_reply_is_let_go_of_and_the_reply_finishes(brain, connect, make_session):
    session, pi = _over_a_reply(brain, connect, make_session)
    reply = pi.messages("play_stream")[1]["id"]
    assert wait_for(lambda: len(pi.messages("listen")) >= 2, seconds=TURNS)
    recording = pi.messages("listen")[1]["recording"]
    # Nothing comes from the satellite, so the listen is taken to have ended - and is stopped there too.
    assert wait_for(lambda: any(message.get("recording") == recording for message in pi.messages("stop_listening")))
    assert not _stopped(pi, reply) and not session._idle.is_set()
    pi.say("played", id=reply)
    # The next turn asks for a listen of its own.
    assert wait_for(lambda: len(pi.messages("listen")) >= 3, seconds=TURNS)
    _ended(session)


def test_a_reply_never_said_to_have_finished_is_given_up_on_and_the_next_turn_listens_on(brain, connect,
                                                                                         make_session, monkeypatch):
    monkeypatch.setattr(session_module, "PLAYBACK_SLACK", 0.5)
    session, pi = _over_a_reply(brain, connect, make_session, "And Tuesday?")
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    # Given up on half a second after its end, by the session's own thread, which a busy machine can keep waiting:
    # given as long as a turn, rather than the usual five seconds.
    assert wait_for(lambda: _stopped(pi, reply), seconds=TURNS)
    heard.put(said(seconds=0.5, before=0, after=0))
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    assert session.conversation.heard[2] == ("And Tuesday?", False)
    # The turn after it may have begun by now: the satellite finishes the third reply as soon as it has it all.
    assert session.conversation.started[:3] == [False, False, False]
    assert _listens_and_replies(pi)[:6] == ["play_stream", "listen", "listen", "play_stream", "listen",
                                            "play_stream"]
    _ended(session)


def test_a_listen_noted_without_a_start_isnt_carried_but_stopped(connect, make_session):
    satellite, pi = connect(conversations=True)
    session = make_session(satellite)
    feed = satellite.listen(open=True)
    session._open_feed = feed
    assert session._carried() is None
    assert feed.ended and session._open_feed is None
    assert wait_for(lambda: pi.messages("listen"))
    recording = pi.messages("listen")[0]["recording"]
    assert wait_for(lambda: any(message.get("recording") == recording for message in pi.messages("stop_listening")))


def test_a_session_gives_claude_the_helper_only_while_one_is_set_up(brain, connect, make_session):
    satellite, _ = connect()
    names = lambda session: {tool["name"] for tool in session.actions.tool_schemas()}  # noqa: E731
    without = make_session(satellite)
    assert names(without) & {"hand_over", "helper_jobs", "stop_job"} == set()
    assert "hand_over" not in without.llm._system_prompt()
    # The brain's one helper, set up with an address and a key as the settings page does.
    brain.helper = SimpleNamespace(set_up=True, can="")
    other, _ = connect(name="kitchen", hostname="kitchen-pi.local")
    session = make_session(other)
    assert {"hand_over", "helper_jobs", "stop_job"} <= names(session)
    assert "call hand_over rather than saying you can't." in session.llm._system_prompt()
    assert "fixed, made or changed" not in session.llm._system_prompt()
    # Once it makes changes, the next request says so.
    brain.helper.may_change = True
    assert "fixed, made or changed" in session.llm._system_prompt()
    # Its address removed, the next request has neither.
    brain.helper.set_up = False
    assert names(session) & {"hand_over", "helper_jobs", "stop_job"} == set()
    assert "hand_over" not in session.llm._system_prompt()


def _websites_helper(handed):
    """A helper which takes jobs for websites, and keeps where he is as each was handed over."""
    return SimpleNamespace(set_up=True, can="", uses_websites=True, sends_websites=True, takes=lambda: ["web"], hand_over=(
        lambda *job, web=None, **more: handed.append(web) or {"success": True, "message": "I'll look into it."}))


@pytest.mark.parametrize("person", ["home", "not_home", None])
def test_a_job_for_websites_from_a_mac_has_the_town_he_lives_in_only_while_it_is_at_home(
        brain, connect, make_session, tmp_path, person):
    handed = []
    brain.helper = _websites_helper(handed)
    brain.config.apply({("journeys", "town"): "Sometown", ("helper", "outcode"): "AB1"})

    def people():
        if person is None:
            raise requests.ConnectionError()
        return [{"id": "person.sam", "state": person}]

    # By what Home Assistant says as well, where there is one, but the Mac's own word goes before that.
    brain.journeys = Journeys(SimpleNamespace(people=people), None, None, ChoiceStore(
        str(tmp_path / "journeys.json"), JOURNEY_DEFAULTS), lambda: {}, goes_out=lambda name: name == "mac")
    satellite, pi = connect("mac", "mac.local", machine="mac")
    session = make_session(satellite)

    def goes_with():
        assert session.actions.execute(Action("hand_over", {"job": "a pitch", "kind": "look", "websites": True})).ok
        return handed[-1]

    home, nowhere = {"town": "Sometown", "postcode": "AB1"}, {"town": "", "postcode": ""}
    # One which never says goes by where Home Assistant has him, as a journey from it does.
    assert goes_with() == (home if person == "home" else nowhere)
    for journeys in (brain.journeys, None):
        session.actions.journeys = journeys
        pi.say("at_home", home=False)
        assert wait_for(lambda: satellite.away) and goes_with() == nowhere
        pi.say("at_home", home=True)
        assert wait_for(lambda: satellite.said_home) and goes_with() == home
    # And one which stays in the house, such as a Pi, is at home whatever he does.
    other, _ = connect("kitchen", "kitchen-pi.local")
    session = make_session(other)
    assert goes_with() == home


def test_a_job_for_websites_from_a_phone_never_has_the_town_he_lives_in_for_where_he_is(brain, connect, make_session):
    handed = []
    brain.helper = _websites_helper(handed)
    brain.config.apply({("journeys", "town"): "Sometown"})
    # The second has an app from before one could say where it is.
    satellites = [connect(name, hostname=f"{name}.local", machine=machine, **more)[0] for name, machine, more in (
        ("kitchen", "pi", {}), ("phone", "phone", {}))]
    for satellite in satellites:
        brain.rooms.seen(satellite.name, satellite.machine == "phone", satellite.machine)
        session = make_session(satellite)
        assert session.actions.execute(Action("hand_over", {"job": "a pitch", "kind": "look", "websites": True})).ok
    assert [web["town"] for web in handed] == ["Sometown", ""]


# The day's article, said after the first reply - see article.py

class FakeArticle:
    """Stands in for the brain's Article: the offer made once unless given back, and the article itself."""

    SPOKEN = "Rain at four, and the backup failed. Say tell me more for the rest."
    OFFER = ARTICLE_OFFER

    def __init__(self, on_take=None):
        self.offer = True
        self.taken = 0
        self.satellites = []
        self.asks = []
        self.rested = 0
        self.given_back = 0
        self.read = 0
        # Called the first time it's taken, for something to happen just then.
        self.on_take = on_take

    def first_talk(self, satellite, ask=True):
        self.taken += 1
        self.satellites.append(satellite)
        self.asks.append(ask)
        on_take, self.on_take = self.on_take, None
        if on_take is not None:
            on_take()
        if not ask:
            return False
        offer, self.offer = self.offer, False
        return offer

    def ask(self, satellite, then):
        self.read += 1
        return self.SPOKEN

    def give_back_spoken(self):
        self.given_back += 1
        self.offer = True

    def rest(self):
        self.rested += 1
        return "The lab is fine."


def test_the_session_gives_its_actions_and_intents_the_brains_article(brain, make_session):
    brain.article = FakeArticle()
    session = make_session()
    assert session.actions.article is brain.article and session.intents.article is brain.article


def test_offered_after_first_reply_and_listened_for(brain, connect, make_session):
    brain.article = FakeArticle()
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="It's ten."), Reply(say="Okay."))
    brain.stt.texts = ["What time is it?", ""]
    pi.answers = [said()]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 3 and len(pi.messages("listen")) == 1 and session._idle.is_set())
    # The question, not the article, with a yes to it set to read the article - and counted as a question is.
    assert brain.tts.said[:2] == ["It's ten.", ARTICLE_OFFER]
    assert session.conversation.asked_first == Action("read_article")
    assert session.conversation.follow_ups == 1
    assert brain.article.read == 0 and brain.article.satellites == [satellite.name]


def test_a_yes_reads_the_article_and_tell_me_more_follows(brain, connect, make_session):
    brain.article = FakeArticle()
    satellite, pi = connect()
    session = make_session(satellite)
    brain.stt.texts = ["What time is it?", "Yes.", "Tell me more."]
    pi.answers = [said(), said()]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 4 and session._idle.is_set())
    assert brain.tts.said[0].startswith("It's ") and brain.tts.said[1:] == [
        FakeArticle.OFFER, FakeArticle.SPOKEN, "The lab is fine."]
    assert brain.article.read == 1 and brain.article.rested == 1


def test_claude_is_told_of_the_offer_while_it_stands(brain, connect, make_session):
    brain.article = FakeArticle()
    satellite, pi = connect()
    session = make_session(satellite)
    brain.stt.texts = ["What time is it?", "Yes please."]
    pi.answers = [said(), said()]
    seen = []
    real = session.conversation.handle
    session.conversation.handle = lambda *a, **k: seen.append(list(session.llm._notes)) or real(*a, **k)
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 3 and session._idle.is_set())
    # Held for Claude while the offer stood, and gone once the yes was answered.
    assert seen[1] == [ARTICLE_OFFER_NOTE] and session.llm._notes == []


def test_a_no_reads_nothing_and_it_is_not_offered_again(brain, connect, make_session):
    brain.article = FakeArticle()
    satellite, pi = connect()
    session = make_session(satellite)
    brain.stt.texts = ["What time is it?", "No.", "What time is it?"]
    pi.answers = [said(), said()]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 3 and session._idle.is_set())
    assert brain.tts.said[1:] == [FakeArticle.OFFER, "Okay, I'll leave it."] and brain.article.read == 0
    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 4 and session._idle.is_set())
    assert brain.tts.said.count(FakeArticle.OFFER) == 1 and brain.article.read == 0


def test_another_request_leaves_the_offer_unanswered_and_not_repeated(brain, connect, make_session, monkeypatch):
    brain.article = FakeArticle()
    satellite, pi = connect()
    session = make_session(satellite)
    asked = []
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: asked.append(text) or {
        "response": "Sorry.", "actions": [], "success": True})
    brain.stt.texts = ["What time is it?", "Play some jazz.", "What time is it?"]
    pi.answers = [said(), said()]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 3 and session._idle.is_set())
    assert brain.tts.said[2] == "Sorry." and asked == ["Play some jazz."] and brain.article.read == 0
    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 4 and session._idle.is_set())
    assert brain.tts.said.count(FakeArticle.OFFER) == 1 and brain.article.read == 0


def test_not_after_stop_or_alarm(brain, connect, make_session):
    brain.article = FakeArticle()
    satellite, pi = connect()
    session = make_session(satellite)
    # A timer going off here, stopped by "Okay." - then a bare "Stop.".
    brain.clock.set_timer(60, satellite=satellite.name)
    brain.clock._tick(time.time() + 61)
    brain.stt.texts = ["Okay.", "Stop.", "What time is it?", ""]
    pi.answers = [said()]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(pi.messages("allow")) == 1 and session._idle.is_set())
    assert not brain.clock.is_ringing()
    pi.wake(said())
    assert wait_for(lambda: len(pi.messages("allow")) == 2 and session._idle.is_set())
    assert FakeArticle.OFFER not in brain.tts.said and brain.article.taken == 0
    # Still there for the next request, whose question is left unheard.
    pi.wake(said())
    assert wait_for(lambda: brain.tts.said[-1:] == [NOT_CAUGHT] and session._idle.is_set())
    assert brain.tts.said[-3].startswith("It's ") and brain.tts.said[-2] == FakeArticle.OFFER


def test_not_mid_conversation(brain, connect, make_session):
    brain.article = FakeArticle()
    session, pi = _in_a_conversation(brain, connect, make_session, Reply(say="Today, you've got..."))
    brain.stt.texts = ["What's on today?"]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("listen"))
    assert brain.tts.said == ["Today, you've got..."] and brain.article.taken == 0
    _ended(session)
    assert brain.tts.said == ["Today, you've got..."] and brain.article.taken == 0


def test_not_typed(brain, connect, make_session):
    brain.article = FakeArticle()
    satellite, pi = connect()
    session = make_session(satellite)
    running(session)

    session.ask("What time is it?")
    assert wait_for(lambda: pi.messages("allow") and session._idle.is_set())
    assert len(brain.tts.said) == 1 and brain.article.taken == 0


def test_not_after_a_question(brain, connect, make_session):
    brain.article = FakeArticle()
    satellite, pi = connect()
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Which room?", listen_again=True), Reply(say="Okay."))
    brain.stt.texts = ["Turn the lights on.", "The kitchen.", ""]
    pi.answers = [said(), said()]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 4 and session._idle.is_set())
    # Not after the question, which waits for its answer - but after the reply to that.
    assert brain.tts.said[:3] == ["Which room?", "Okay.", FakeArticle.OFFER]
    assert session.conversation.heard == [("Turn the lights on.", False), ("The kitchen.", True)]
    assert brain.article.taken == 1 and session.conversation.asked_first == Action("read_article")
    # Asked with the satellite's own name.
    assert brain.article.satellites == [satellite.name]


def test_not_offered_with_no_follow_ups_left_but_the_write_starts_and_it_waits_for_the_next_reply(
        brain, connect, make_session):
    brain.config.data["thresholds"] = {"max_follow_ups": 0}
    brain.article = FakeArticle()
    satellite, pi = connect()
    session = make_session(satellite)
    brain.stt.texts = ["What time is it?"]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 1 and session._idle.is_set())
    assert pi.messages("listen") == [] and session.conversation.asked_first is None
    assert brain.article.asks == [False] and brain.article.offer is True and session.conversation.follow_ups == 0
    # With one left, the next reply has it.
    brain.config.data["thresholds"] = {"max_follow_ups": 3}
    session.conversation.max_follow_ups = 3
    brain.stt.texts = ["What time is it?", ""]
    pi.answers = [said()]
    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 4 and session._idle.is_set())
    assert brain.tts.said[2] == FakeArticle.OFFER and brain.article.asks == [False, True]


def test_not_after_a_reply_talked_over(brain, connect, make_session):
    brain.article = FakeArticle()
    satellite, pi = connect()
    session = make_session(satellite)
    brain.stt.texts = ["What time is it?", "What time is it?", "What time is it?", ""]
    pi.answers = [said()]
    pi.held = {1}
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("play_stream"))
    # Woken over the first reply: neither it nor the request said over it has the article after it.
    pi.wake(said(), talked_over=True)
    assert wait_for(lambda: len(brain.tts.said) == 2 and session._idle.is_set())
    assert brain.article.taken == 0
    # It's still there for the next request.
    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 5 and session._idle.is_set())
    assert brain.tts.said[3] == FakeArticle.OFFER


def test_not_after_a_reply_which_puts_the_computer_to_sleep(brain, connect, make_session):
    brain.article = FakeArticle()
    satellite, pi = connect()
    session = make_session(satellite)
    done = []
    session.conversation = ScriptedConversation(
        Reply(say="Putting your PC to sleep.", after=[lambda: done.append(True) or {"success": True}]),
        Reply(say="Okay."))
    brain.stt.texts = ["Put my PC to sleep.", "Thanks.", ""]
    pi.answers = [said()]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: done and len(pi.messages("allow")) == 1 and session._idle.is_set())
    assert brain.tts.said == ["Putting your PC to sleep."] and brain.article.taken == 0
    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 4 and session._idle.is_set())
    assert brain.tts.said[1:3] == ["Okay.", FakeArticle.OFFER]


def test_not_while_a_timer_rings_here(brain, connect, make_session):
    brain.article = FakeArticle()
    satellite, pi = connect()
    session = make_session(satellite)
    brain.clock.set_timer(60, satellite=satellite.name)
    brain.stt.texts = ["What time is it?", "What time is it?", "What time is it?", ""]
    pi.answers = [said()]
    pi.held = {1}
    running(session)

    pi.wake(said())
    assert wait_for(lambda: pi.messages("play_stream"))
    # The timer comes due as the reply is said.
    brain.clock._tick(time.time() + 61)
    pi.say("played", id=pi.messages("play_stream")[0]["id"])
    assert wait_for(lambda: len(pi.messages("allow")) == 1 and session._idle.is_set())
    assert len(brain.tts.said) == 1 and brain.article.taken == 0
    # Heard by the next request, which stops it and so wants quiet...
    pi.wake(said())
    assert wait_for(lambda: len(pi.messages("allow")) == 2 and session._idle.is_set())
    assert not brain.clock.is_ringing() and brain.article.taken == 0
    # ...so the article comes after the one after that.
    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 5 and session._idle.is_set())
    assert brain.tts.said[3] == FakeArticle.OFFER


def _woken(pi, satellite):
    """Has the user say the wake word and a request now, and waits for the brain to have the wake."""
    pi.wake(said())
    assert wait_for(lambda: not satellite.wakes.empty())


def test_not_when_woken_again_as_the_reply_ends(brain, connect, make_session, monkeypatch):
    brain.article = FakeArticle()
    satellite, pi = connect()
    session = make_session(satellite)
    brain.stt.texts = ["What time is it?", "What time is it?", ""]
    pi.answers = [said()]
    real_say = session._say
    replies = []

    def say(message, **kwargs):
        heard = real_say(message, **kwargs)
        replies.append(message)
        if len(replies) == 1:
            # "Hey Nova" again, just as the first reply ended.
            _woken(pi, satellite)
        return heard

    monkeypatch.setattr(session, "_say", say)
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 4 and session._idle.is_set())
    # Not taken, so neither said over his next request nor lost: it comes after that one's reply.
    assert brain.tts.said[2] == FakeArticle.OFFER
    assert brain.article.taken == 1 and brain.article.given_back == 0


def test_given_back_when_woken_again_as_it_was_taken(brain, connect, make_session, monkeypatch):
    satellite, pi = connect()
    brain.article = FakeArticle(on_take=lambda: _woken(pi, satellite))
    session = make_session(satellite)
    asked = []
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: asked.append(text) or {
        "response": "Sorry.", "actions": [], "success": True})
    brain.stt.texts = ["What time is it?", "Tell me more.", "What time is it?", ""]
    pi.answers = [said()]
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 2 and session._idle.is_set())
    # Nothing of it was said, so it's given back, and "tell me more" isn't about it.
    assert brain.tts.said[1] == "Sorry." and asked == ["Tell me more."]
    assert brain.article.given_back == 1 and brain.article.rested == 0
    pi.wake(said())
    assert wait_for(lambda: len(brain.tts.said) == 5 and session._idle.is_set())
    assert brain.tts.said[3] == FakeArticle.OFFER and brain.article.taken == 2


@pytest.mark.parametrize("talked_over", [False, True], ids=["before it reached the satellite", "part way through"])
def test_given_back_only_when_woken_before_any_of_it_was_heard(brain, connect, make_session, talked_over):
    brain.article = FakeArticle()
    satellite, pi = connect()
    session = make_session(satellite)
    brain.stt.texts = ["What time is it?", "What time is it?", ""]
    pi.answers = [said()]
    # The article plays on until the wake word is heard.
    pi.held = {2}
    running(session)

    pi.wake(said())
    assert wait_for(lambda: len(pi.messages("play_stream")) == 2)
    pi.wake(said(), talked_over=talked_over)
    if talked_over:
        # He heard some of it, and asked over it for something else: it isn't said again.
        assert wait_for(lambda: len(brain.tts.said) == 3 and session._idle.is_set())
        assert brain.tts.said[1] == FakeArticle.OFFER and brain.article.given_back == 0
    else:
        assert wait_for(lambda: len(brain.tts.said) == 5 and session._idle.is_set())
        assert brain.tts.said[1] == brain.tts.said[3] == FakeArticle.OFFER and brain.article.given_back == 1



# Listened after what Nova says by itself which invites an answer

def _said_by_itself(brain, connect, make_session, texts, **satellite):
    brain.article = FakeArticle()
    brain.article.offer = False
    sat, pi = connect(**satellite) if satellite else connect()
    session = make_session(sat)
    brain.stt.texts = list(texts)
    pi.answers = [said() for _ in texts]
    running(session)
    return session, pi


def test_the_article_said_when_ready_is_listened_after_for_tell_me_more(brain, connect, make_session):
    # Brought up to date and said when ready, it ended "Say tell me more for the rest." with the microphone shut.
    session, pi = _said_by_itself(brain, connect, make_session, ["Tell me more."])
    assert session.announce(FakeArticle.SPOKEN) is True
    session.conversation.intents.article_given()
    assert session.listen_after("article") is True
    assert wait_for(lambda: brain.article.rested == 1 and session._idle.is_set())
    assert brain.tts.said[-1] == "The lab is fine."
    assert len(pi.messages("listen")) == 1
    # Counted as a follow-up, so a television can't keep the microphone open.
    assert session.conversation.follow_ups == 1
    # Heard with no wake word, so the room's talk may be taken for what it is.
    assert session.conversation.unwoken is True


def test_nothing_said_after_what_nova_said_by_itself_is_only_the_falling_sound(brain, connect, make_session):
    session, pi = _said_by_itself(brain, connect, make_session, [""])
    assert session.announce("About the backup: it failed because the PC was off.") is True
    said_before = list(brain.tts.said)
    assert session.listen_after("more") is True
    assert wait_for(lambda: len(brain.stt.made) == 1 and session._idle.is_set())
    assert brain.tts.said == said_before
    assert _sounds(pi)[-1] == "not_heard.wav"


def test_what_is_said_after_what_nova_said_by_itself_is_a_fresh_request(brain, connect, make_session):
    session, pi = _said_by_itself(brain, connect, make_session, ["What time is it?"])
    session.announce("Your download of Gooba is ready. Want me to play it?")
    assert session.listen_after("more") is True
    assert wait_for(lambda: len(brain.stt.made) == 1 and session._idle.is_set())
    assert brain.tts.said[-1].startswith("It's ")


def test_nothing_is_listened_after_at_a_muted_satellite(brain, connect, make_session):
    session, pi = _said_by_itself(brain, connect, make_session, ["Tell me more."])
    session.set_muted(True)
    assert session.listen_after("article") is False
    assert pi.messages("listen") == []


def test_a_computer_which_listens_on_a_press_is_listened_after_whatever_the_mute(brain, connect, make_session):
    session, pi = _said_by_itself(brain, connect, make_session, ["Tell me more."], name="mac", hostname="mac.local",
                                  push_to_talk=True)
    session.set_muted(True)
    assert session.listen_after("article") is True
    assert wait_for(lambda: pi.messages("listen"))


def test_nothing_is_listened_after_once_he_has_woken_nova_again(brain, connect, make_session):
    session, pi = _said_by_itself(brain, connect, make_session, ["What time is it?"])
    session._idle.clear()
    assert session.listen_after("more") is False
    session._idle.set()
    session.satellite.wakes.put({"talked_over": False, "pre_roll": 0, "feed": session.satellite.listen()})
    assert session.listen_after("more") is False


def test_listen_after_knows_only_its_own_kinds(brain, connect, make_session):
    session, pi = _said_by_itself(brain, connect, make_session, [])
    with pytest.raises(ValueError):
        session.listen_after("news")


def test_nothing_is_listened_after_an_announcement_stopped_with_stop(brain, connect, make_session):
    session, pi = _said_by_itself(brain, connect, make_session, ["Tell me more."])
    assert session.announce(FakeArticle.SPOKEN) is True
    # Stop pressed in Home Assistant or on the page as it was said: he wanted quiet.
    session.stop_what_rings_and_speaks()
    assert session.listen_after("article") is False
    assert pi.messages("listen") == []
    # The next one, not stopped, is.
    assert session.announce(FakeArticle.SPOKEN) is True
    assert session.listen_after("article") is True


def test_nothing_is_listened_after_while_another_announcement_or_a_ring_or_something_typed_waits(
        brain, connect, make_session):
    session, pi = _said_by_itself(brain, connect, make_session, ["Tell me more."])
    session.announce(FakeArticle.SPOKEN)
    # Another announcement going: the listen would silence it part way.
    with session._announcing:
        assert session.listen_after("more") is False
    # A timer or an alarm ringing: what the microphone heard could stop it.
    real = brain.clock.ringing_state
    brain.clock.ringing_state = lambda satellite=None: dict(NOTHING_RINGING, insistent=True)
    assert session.listen_after("more") is False
    brain.clock.ringing_state = real
    # Something typed waiting: it's answered first.
    session._typed.put(("What time is it?", time.monotonic()))
    assert session.listen_after("more") is False
    assert pi.messages("listen") == []


def test_listening_after_marks_the_session_busy_so_an_announcement_waits_for_it(brain, connect, make_session):
    session, pi = _said_by_itself(brain, connect, make_session, [""])
    session.announce(FakeArticle.SPOKEN)
    session._idle.set()
    real_put = session.satellite.wakes.put
    seen = []
    session.satellite.wakes.put = lambda wake: seen.append(session._idle.is_set()) or real_put(wake)
    assert session.listen_after("more") is True
    assert seen == [False]


def test_something_typed_while_it_listens_after_ends_the_listen_and_is_answered(brain, connect, make_session):
    session, pi = _said_by_itself(brain, connect, make_session, ["Tell me more."])
    pi.held = set()
    session.announce(FakeArticle.SPOKEN)
    session.conversation.intents.article_given()
    pi.answers = []
    assert session.listen_after("article") is True
    assert wait_for(lambda: session._answer_feed is not None)
    session.ask("What time is it?")
    assert wait_for(lambda: session._idle.is_set() and brain.tts.said[-1].startswith("It's "))


# Where the user is, and journeys, at a phone (28 Dec)

def test_a_phone_with_an_app_which_knows_of_journeys_is_asked_where_it_is(make_session, connect):
    satellite, phone = connect(name="phone", machine="phone", push_to_talk=True, app=7)
    session = make_session(satellite)
    assert session.actions.phone is satellite and session.intents.goes_places()
    answers = threading.Thread(target=lambda: (wait_for(lambda: phone.messages("where")), phone.say(
        "here", id=phone.messages("where")[0]["id"], latitude=55.5, longitude=3.25, accuracy=5, age=1,
        place="Example Road, Sometown")), daemon=True)
    answers.start()
    assert session.conversation.handle("Where am I?").say == "You're near Example Road, Sometown."
    assert phone.messages("where")[0]["name"] is True


@pytest.mark.parametrize("hello", [{"machine": "phone", "push_to_talk": True, "app": 6}, {"machine": "pc", "push_to_talk": True}])
def test_an_older_app_and_every_other_satellite_is_never_asked_where_it_is(make_session, connect, hello):
    satellite, other = connect(name="phone", **hello)
    session = make_session(satellite)
    assert session.actions.phone is None and not session.intents.goes_places()
    assert session.intents.match("Where am I?") is None and session.intents.match("Take me to work.") is None
    assert not other.messages("where")


def test_a_journey_asked_for_outright_is_opened_after_the_time_and_what_came_of_it_is_said(brain, make_session, connect):
    satellite, phone = connect(name="phone", machine="phone", push_to_talk=True, app=7)
    session = make_session(satellite)
    way = {"place": "Work", "destination": "the station", "mode": "driving", "app": "waze"}
    order = []

    def open_way(place, destination, mode, app, phone, satellite=None):
        order.append(list(brain.tts.said))
        phone.open_journey(app, place, mode, wait=0)
        return {"success": True, "message": "It's in your notifications.", "as_asked": False}

    session.actions.journeys = SimpleNamespace(
        ask=lambda *args, phone, open_in, **kwargs: {"success": True, "message": "It's 24 minutes to Work.",
                                                     "opens": Action("open_journey", way)} if open_in else {},
        open_way=open_way)
    session._reply_to("Take me to work.", follow_up=False, timeline=FakeTimeline())
    # The time is over before anything is opened on the phone, and the rest comes after.
    assert order == [["It's 24 minutes to Work."]]
    assert brain.tts.said == ["It's 24 minutes to Work.", "It's in your notifications."]
    assert wait_for(lambda: phone.messages("open_journey"))


@pytest.mark.parametrize("over", [{"talked_over": True}, {"cut_in": "voice", "talked_over": True}])
def test_a_journey_isnt_opened_when_he_talks_over_the_time(brain, make_session, connect, monkeypatch, over):
    # "Hey Nova, stop", or in a conversation his voice alone, over "It's 24 minutes to work.": the wake has been taken
    # off the queue by then, so nothing else says that he is talking.
    satellite, phone = connect(name="phone", machine="phone", push_to_talk=True, app=7)
    session = make_session(satellite)
    done, said = [], []
    monkeypatch.setattr(session, "_say", lambda message, timeline=None, listen=False: said.append(message) or (
        over if listen else None))
    session.actions.journeys = SimpleNamespace(
        ask=lambda *args, **kwargs: {"success": True, "message": "It's 24 minutes to Work.",
                                     "opens": Action("open_journey", {"place": "Work"})},
        open_way=lambda **kwargs: done.append(kwargs) or {"success": True, "message": "It's in your notifications."})
    heard_over, _ = session._reply_to("Take me to work.", follow_up=False, timeline=FakeTimeline())
    assert heard_over == over
    assert done == [] and said == ["It's 24 minutes to Work."] and not phone.messages("open_journey")


def test_his_street_is_never_in_what_a_plan_is_written_up_from(brain, make_session, connect):
    # The turns of a conversation marked to be written up go to Claude, and into his notes.
    kept = []
    brain.open_conversation = talk = OpenConversation(lambda: {"enabled": True}, answered=lambda turns, number: kept.append(turns))
    satellite, phone = connect(name="phone", machine="phone", push_to_talk=True, app=7, conversations=True)
    session = make_session(satellite)
    satellite.ask_where = lambda name=False: {"latitude": 55.5, "longitude": 3.25, "accuracy": 5.0, "age": 1.0,
                                              "place": "Example Road, Sometown"}
    talk.start("phone")
    session._reply_to("Where am I?", follow_up=False, timeline=FakeTimeline())
    assert brain.tts.said == ["You're near Example Road, Sometown."]
    assert [(turn["user"], turn["assistant"]) for turn in kept[-1]] == [("Where am I?", "I said where you are.")]


def test_only_a_phone_in_the_car_wants_a_clear_yes(make_session, connect):
    for drive, in_car in (("car", True), ("walk", False), (None, False)):
        satellite, _ = connect(name=f"phone-{drive}", machine="phone", push_to_talk=drive != "car", app=7, drive=drive)
        assert make_session(satellite).conversation.at_phone_in_car() is in_car


def _opens_after(session, done, place=1):
    """Has a scripted reply leave something to be done only if he lets it be said."""
    session.conversation.replies[place].after_heard.append(lambda: done.append(True) or {"success": True})


def test_words_begun_over_the_end_of_a_reply_keep_the_way_from_being_opened(brain, connect, make_session):
    # The reply is said to its end, dipped, so it wasn't heard over - and his words are his next turn all the same.
    # As in test_a_voice_still_going_as_the_reply_ends_starts_the_next_turn.
    done = []
    session, pi = _over_a_reply(brain, connect, make_session, _LateWords("Stop"), "Stop that.",
                                setup=lambda session: _opens_after(session, done))
    talking = threading.Event()
    heard = _open_microphone(pi, talking=talking)
    reply = pi.messages("play_stream")[1]["id"]
    heard.put(said(seconds=1.0, before=0.96, after=0))
    talking.set()
    assert wait_for(lambda: _fades(pi, reply))
    pi.say("played", id=reply)
    assert wait_for(lambda: len(brain.stt.made) >= 4, seconds=TURNS)
    talking.clear()
    assert wait_for(lambda: len(pi.messages("play_stream")) >= 3, seconds=TURNS)
    assert not _stopped(pi, reply) and done == []
    _ended(session)


def test_only_listening_noises_over_the_end_of_a_reply_leave_the_way_to_be_opened(brain, connect, make_session):
    done = []
    session, pi = _over_a_reply(brain, connect, make_session, "Yeah", "And Tuesday?",
                                setup=lambda session: _opens_after(session, done))
    heard = _open_microphone(pi)
    reply = pi.messages("play_stream")[1]["id"]
    heard.put(said(seconds=1.0, before=0.5, after=0))
    assert wait_for(lambda: _fades(pi, reply))
    pi.say("played", id=reply)
    assert wait_for(lambda: done == [True], seconds=TURNS)
    _ended(session)


@pytest.mark.parametrize("wake", [{"talked_over": False}, {"talked_over": False, "pressed": True}, None])
def test_hey_nova_or_a_press_straight_after_the_time_keeps_the_way_from_being_opened(connect, make_session, monkeypatch, wake):
    satellite, _ = connect(name="phone", machine="phone", push_to_talk=True, app=7)
    session = make_session(satellite)
    monkeypatch.setattr(session, "_say", lambda message, timeline=None, listen=False: None)
    done = []
    session.conversation = ScriptedConversation(Reply(
        say="It's 24 minutes to Work.", after_heard=[lambda: done.append(time.monotonic()) or {"success": True}]))
    began = time.monotonic()
    if wake is not None:
        threading.Timer(0.2, lambda: satellite.wakes.put(wake)).start()
    session._reply_to("Take me to work.", follow_up=False, timeline=FakeTimeline())
    if wake is None:
        assert len(done) == 1 and 0.5 <= done[0] - began < 3
    else:
        # It is still there, to be his next request.
        assert done == [] and satellite.wakes.get_nowait() is wake


@pytest.mark.parametrize("press", ["ends the turn", "cuts in"])
def test_a_press_while_a_conversation_hears_him_already_keeps_the_way_from_being_opened(
        connect, make_session, monkeypatch, press):
    # The listen for his next turn is open as the reply ends, with headphones on, so no wake is sent for it.
    satellite, _ = connect(name="phone", machine="phone", push_to_talk=True, app=7, drive="walk")
    session, feed, done = make_session(satellite), AudioFeed(), []
    monkeypatch.setattr(session, "_say", lambda message, timeline=None, listen=False: None)
    session._open_feed = feed
    session.conversation = ScriptedConversation(Reply(
        say="It's 24 minutes to Work.", after_heard=[lambda: done.append(True) or {"success": True}]))
    threading.Timer(0.2, lambda: feed.end(pressed=True) if press == "ends the turn" else feed.cut_in.set()).start()
    session._reply_to("Take me to work.", follow_up=False, timeline=FakeTimeline())
    assert done == [] and session._open_feed is feed


def test_on_a_walk_with_headphones_on_a_journey_is_on_foot_unless_he_says_otherwise(connect, make_session):
    for drive, headphones, way in (("walk", True, "walking"), ("walk", False, "driving"), ("car", True, "driving"),
                                   (None, True, "driving")):
        satellite, _ = connect(name=f"phone-{drive}-{headphones}", machine="phone", push_to_talk=drive != "car", app=7,
                               drive=drive)
        session = make_session(satellite)
        asked = []
        session.actions.journeys = SimpleNamespace(ask=lambda place, mode, *args, **kwargs: asked.append(mode) or {
            "success": True, "message": "The time."})
        # They may come off, or go on, in the middle of it.
        satellite.echo_unheard = headphones
        session._reply_to("Take me to work.", follow_up=False, timeline=FakeTimeline())
        session.actions.execute(Action("journey", {"place": "work"}, from_model=True))
        session._reply_to("Take me to work by car.", follow_up=False, timeline=FakeTimeline())
        assert asked == [way, way, "driving"]


# A chain of questions at the Mac, whose last one nobody listened after (29 Dec)

PARK = "The nearest I found is Example Park, 16 miles, 5 hours and 20 minutes on foot. Is that the one?"


def _at_the_mac(brain, connect, make_session, monkeypatch, *heard, journey=None):
    """
    A press at a Mac which travels, with the real conversation and actions, and a Claude which asks for the walk to the
    park, asks a question of its own, and asks for the walk again. Gives the session, the Mac and its thread.
    """
    walk = Action("journey", {"place": "Example Park", "mode": "walking"}, from_model=True)
    there = Action("journey_there", {"place": "Example Park", "mode": "walking"})
    satellite, mac = connect("macbook", machine="mac", push_to_talk=True)
    session = make_session(satellite)
    session.actions.journeys = SimpleNamespace(ask=journey or (lambda *args, **kwargs: (
        {"success": True, "message": "The walk to Example Park is 5 hours and 20 minutes, 16 miles."} if "known" in kwargs
        else {"success": True, "message": PARK, "ask_first": there})))
    replies = [_claude("Okay.", walk), _claude("I haven't given you a distance yet. Do you want me to check the walk?"),
               *[_claude("Okay.", walk) for _ in range(9)]]
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: replies.pop(0))
    brain.stt.texts = ["How long of a walk to Example Park", *heard]
    mac.answers = [said() for _ in heard]
    thread = running(session)
    mac.wake(said(), pressed=True)
    return session, mac, thread


def _claude(response, *actions):
    return {"response": response, "actions": list(actions), "success": True}


def test_a_question_of_novas_own_at_the_end_of_a_chain_is_still_listened_after(brain, connect, make_session, monkeypatch, caplog):
    # She asked "Is that the one?" once more and closed the microphone: he heard it cut off, and the log had nothing.
    with caplog.at_level(logging.INFO):
        session, mac, thread = _at_the_mac(brain, connect, make_session, monkeypatch, "No.", "Wait how far away was that one you said",
                                           "Yeah", "Yes.")
        assert wait_for(lambda: mac.messages("allow"), seconds=TURNS)
    assert brain.tts.said == [PARK, "Okay. Which one did you mean?", "I haven't given you a distance yet. Do you want me to check the walk?",
                              PARK, "The walk to Example Park is 5 hours and 20 minutes, 16 miles."]
    assert len(mac.messages("listen")) == 4


def test_the_microphone_isnt_kept_open_for_ever_by_her_own_questions(brain, connect, make_session, monkeypatch, caplog):
    # As a television which answers each would.
    with caplog.at_level(logging.INFO):
        session, mac, thread = _at_the_mac(brain, connect, make_session, monkeypatch, *["And another thing."] * 12)
        assert wait_for(lambda: mac.messages("allow"), seconds=2 * TURNS)
    assert len(mac.messages("listen")) == 6
    assert "Asked something, but enough has been asked in a row, so nothing is listened for" in caplog.text


def test_the_log_says_what_came_of_each_reply(brain, connect, make_session, caplog):
    satellite, mac = connect("macbook", machine="mac", push_to_talk=True)
    session = make_session(satellite)
    session.conversation = ScriptedConversation(Reply(say="Okay."), Reply(ignored=True), Reply(say="Okay."))
    with caplog.at_level(logging.INFO):
        session._reply_to("Do that.", follow_up=False, timeline=FakeTimeline())
        assert "Said a reply of 5 characters on the macbook satellite" in caplog.text
        session._reply_to("Um.", follow_up=False, timeline=FakeTimeline())
        assert "The turn ended with nothing said: ignored" in caplog.text
        satellite.close()
        assert wait_for(lambda: not satellite.connected)
        session._reply_to("Do that.", follow_up=False, timeline=FakeTimeline())
    assert "A reply of 5 characters didn't reach the macbook satellite" in caplog.text


def test_a_turn_which_is_stuck_says_so_and_where_it_is(brain, connect, make_session, monkeypatch, caplog):
    monkeypatch.setattr(session_module, "LONGEST_TURN_WORK", 0.05)
    satellite, mac = connect("macbook", machine="mac", push_to_talk=True)
    session, go = make_session(satellite), threading.Event()

    class Stuck(ScriptedConversation):
        def handle(self, text, **kwargs):
            go.wait(TURNS)
            return super().handle(text, **kwargs)

    session.conversation = Stuck(Reply(say="Okay."))
    turn = threading.Thread(target=session._reply_to, args=("Do that.", False, FakeTimeline()), daemon=True)
    with caplog.at_level(logging.INFO):
        turn.start()
        assert wait_for(lambda: brain.tts.said)
    assert brain.tts.said == ["That's taking too long. Try again in a moment."]
    assert "still being worked out" in caplog.text and "go.wait(TURNS)" in caplog.text
    # Nor is what it comes to in the end said over whatever he is at by then.
    go.set()
    turn.join(TURNS)
    assert brain.tts.said == ["That's taking too long. Try again in a moment."] and "came too late" in caplog.text


def test_a_turn_which_comes_to_something_in_time_has_no_word_of_it(brain, connect, make_session, monkeypatch, caplog):
    monkeypatch.setattr(session_module, "LONGEST_TURN_WORK", 0.3)
    session = make_session(connect("macbook", machine="mac", push_to_talk=True)[0])
    session.conversation = ScriptedConversation(Reply(say="Okay."))
    session._reply_to("Do that.", follow_up=False, timeline=FakeTimeline())
    time.sleep(0.5)
    assert brain.tts.said == ["Okay."] and "worked out" not in caplog.text


# Said again when he asks for it

def _answered_by_claude(session, monkeypatch, reply="It sails at noon."):
    """Has Claude answer everything a session asks it with one reply, and gives what it's asked as it is."""
    asked = []
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: asked.append(text) or {
        "response": reply, "actions": [], "success": True})
    return asked


def _asks_in_turn(brain, session, pi, *texts):
    """Has each thing said to a running session in turn after the wake word, and waits for the last to be over."""
    brain.stt.texts = list(texts)
    for _ in texts:
        before = len(pi.messages("allow"))
        pi.wake(said())
        assert wait_for(lambda: len(pi.messages("allow")) > before and session._idle.is_set(), seconds=TURNS)


def test_what_nova_said_by_itself_is_said_again_word_for_word(brain, connect, make_session, monkeypatch):
    # Claude isn't told what Nova says by itself, only of it, so it answered with what it had been told before that.
    satellite, pi = connect()
    session = make_session(satellite)
    asked = _answered_by_claude(session, monkeypatch, reply="The change for the music is ready.")
    running(session)
    session.llm.note("You have just told them of a change your helper is making.")
    assert session.announce("The film server is running again.") is True

    _asks_in_turn(brain, session, pi, "Can you repeat that?", "Say that again, please.")
    assert brain.tts.said == ["The film server is running again."] * 3 and asked == []
    # It may be somebody else's words, so Claude's history has only that they were said again.
    assert [turn["user"] for turn in session.llm.history] == ["Can you repeat that?", "Say that again, please."]
    assert not any("film server" in turn["assistant"] for turn in session.llm.history)


def test_an_answer_is_said_again_whoever_gave_it(brain, connect, make_session, monkeypatch):
    satellite, pi = connect()
    session = make_session(satellite)
    asked = _answered_by_claude(session, monkeypatch)
    running(session)
    _asks_in_turn(brain, session, pi, "When does the ferry sail?", "Pardon?", "What time is it?", "What did you say?")
    assert asked == ["When does the ferry sail?"]
    assert brain.tts.said[:2] == ["It sails at noon."] * 2
    assert brain.tts.said[2].startswith("It's ") and brain.tts.said[3] == brain.tts.said[2]


def test_a_reply_talked_over_is_said_again_whole(brain, connect, make_session, monkeypatch):
    satellite, pi = connect()
    session = make_session(satellite)
    asked = _answered_by_claude(session, monkeypatch, reply="First the ferry, then the train.")
    brain.stt.texts = ["How do I get there?", "Say that again."]
    pi.held = {1}
    running(session)
    pi.wake(said())
    assert wait_for(lambda: pi.messages("play_stream"))
    pi.wake(said(), talked_over=True)
    assert wait_for(lambda: len(brain.tts.said) == 2 and session._idle.is_set())
    assert brain.tts.said == ["First the ferry, then the train."] * 2 and asked == ["How do I get there?"]


def test_an_announcement_the_wake_word_stopped_is_said_again_whole(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    running(session)
    pi.held = {1}
    announcing = threading.Thread(target=session.announce, args=("Your phone's battery is down to 15%.",), daemon=True)
    announcing.start()
    assert wait_for(lambda: pi.messages("play_stream"))
    brain.stt.texts = ["What was that?"]
    pi.wake(said())
    # The satellite silences it as it hears the wake word.
    pi.say("played", id=pi.messages("play_stream")[0]["id"], stopped=True, position=500)
    assert wait_for(lambda: len(brain.tts.said) == 2 and session._idle.is_set())
    assert brain.tts.said == ["Your phone's battery is down to 15%."] * 2


def test_what_a_routine_said_by_itself_is_said_again(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    running(session)
    session.run_routine({"name": "Morning", "steps": ["what time is it"]})
    _asks_in_turn(brain, session, pi, "Sorry, what?")
    assert len(brain.tts.said) == 2 and brain.tts.said[0] == brain.tts.said[1]


def test_with_nothing_said_lately_nova_says_so(brain, connect, make_session, monkeypatch):
    nothing = "I haven't said anything for a while."
    satellite, pi = connect()
    session = make_session(satellite)
    asked = _answered_by_claude(session, monkeypatch)
    running(session)
    _asks_in_turn(brain, session, pi, "Repeat that.")
    assert brain.tts.said == [nothing]
    # As long ago as Claude forgets what was said, it's over.
    session.announce("The washing's done.")
    session._spoke_at -= 301
    session._last_said = replace(session._last_said, at=session._last_said.at - 301)
    _asks_in_turn(brain, session, pi, "Repeat that.")
    assert brain.tts.said == [nothing, "The washing's done.", nothing] and asked == []


def test_what_is_said_again_is_what_was_said_here(brain, connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    make_session(connect("kitchen", "kitchen-pi.local")[0]).announce("The oven's hot.")
    running(session)
    session.announce("The washing's done.")
    _asks_in_turn(brain, session, pi, "What did you say?")
    assert brain.tts.said == ["The oven's hot.", "The washing's done.", "The washing's done."]


def test_not_having_caught_something_isnt_what_is_said_again(brain, connect, make_session, monkeypatch):
    # "Repeat that" heard as nothing, then said once more, would otherwise only ever repeat "I didn't catch that."
    satellite, pi = connect()
    session = make_session(satellite)
    running(session)
    session.announce("The washing's done.")
    _asks_in_turn(brain, session, pi, "", "Repeat that.")
    assert brain.tts.said == ["The washing's done.", NOT_CAUGHT, "The washing's done."]
    # Nor what's only said before an answer, unless that is all there was.
    session._say_first("Let me check.")
    assert session._said_last().words == "The washing's done."
    session._last_said = None
    session._say_first("Let me check.")
    assert session._said_last().words == "Let me check."


def test_an_announcement_the_satellite_refused_isnt_what_was_said_last(connect, make_session):
    satellite, pi = connect()
    session = make_session(satellite)
    session.announce("The washing's done.")
    session._idle = _OutlastedWait()
    pi.refusing = True
    assert session.announce("Your phone's battery is down to 5%.") is False
    assert session._said_last().words == "The washing's done."
    pi.refusing = False
    assert session.announce("Your phone's battery is down to 5%.") is True
    assert session._said_last().words == "Your phone's battery is down to 5%."


def test_a_question_said_again_is_still_the_question(brain, connect, make_session, monkeypatch):
    brain.article = FakeArticle()
    satellite, pi = connect()
    session = make_session(satellite)
    asked = _answered_by_claude(session, monkeypatch)
    # And after the article he says nothing more.
    brain.stt.texts = ["What time is it?", "Pardon?", "Yes.", ""]
    pi.answers = [said(), said(), said()]
    running(session)
    pi.wake(said())
    assert wait_for(lambda: len(brain.stt.made) == 4 and session._idle.is_set(), seconds=TURNS)
    assert brain.tts.said[1:] == [ARTICLE_OFFER, ARTICLE_OFFER, FakeArticle.SPOKEN]
    assert asked == [] and brain.article.read == 1


def test_what_is_asked_in_the_quiet_of_a_conversation_is_said_again_there(brain, connect, make_session, monkeypatch):
    session, pi = _a_session_with_conversations(brain, connect, make_session)
    asked = _answered_by_claude(session, monkeypatch, reply="Which ferry?")
    brain.stt.texts = ["Let's talk.", "When does it sail?", "Sorry, say that again?", "The noon one."]
    pi.answers = [said(before=0, after=2) for _ in range(3)]
    running(session)
    pi.wake(said())
    assert wait_for(lambda: len(asked) == 2, seconds=TURNS)
    assert brain.tts.said[:3] == ["Go ahead.", "Which ferry?", "Which ferry?"]
    assert asked == ["When does it sail?", "The noon one."]
    _ended(session)


def test_typed_it_is_said_again_as_any_answer_is(brain, connect, make_session, monkeypatch):
    satellite, pi = connect()
    session = make_session(satellite)
    asked = _answered_by_claude(session, monkeypatch)
    running(session)
    session.announce("The washing's done.")
    session.ask("What did you say?")
    assert wait_for(lambda: len(brain.tts.said) == 2 and session._idle.is_set())
    assert brain.tts.said == ["The washing's done."] * 2 and asked == [] and pi.messages("listen") == []


def test_claude_is_told_what_runs_in_the_home_as_it_was_last_read(brain, make_session):
    brain.helper = SimpleNamespace(set_up=True, may_change=True)
    session = make_session()
    assert "Navidrome" not in session.llm._system_prompt()
    brain.registry = SimpleNamespace(service_names=["Navidrome"])
    assert "Navidrome" in session.llm._system_prompt()
    brain.helper.set_up = False
    assert "Navidrome" not in session.llm._system_prompt()


# A number called from the phone - see docs/decisions/0060. It is Ofcom's for drama.

def _yes_to_a_call(brain, connect, make_session, monkeypatch, app=8, **hello):
    """A phone at which she has just offered to call the number Claude found, with its session."""
    brain.from_nova, brain.in_earshot = None, lambda name: []
    satellite, phone = connect(name="phone", machine="phone", push_to_talk=True, app=app, **hello)
    session = make_session(satellite)
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: {**_claude("Their number is 0191 498 0123."), "answers": True})
    session._reply_to("What's their number?", follow_up=False, timeline=FakeTimeline())
    return session, satellite, phone


def test_a_call_begins_once_she_has_said_so_and_what_else_came_of_it_is_said(brain, make_session, connect, monkeypatch):
    session, satellite, phone = _yes_to_a_call(brain, connect, make_session, monkeypatch)
    assert brain.tts.said == ["Their number is 0191 498 0123. Shall I call them?"]
    said_by_then, ask = [], satellite.call
    monkeypatch.setattr(satellite, "call", lambda number, name="": said_by_then.append(list(brain.tts.said)) or ask(number, name, wait=5))
    answers = threading.Thread(target=lambda: (wait_for(lambda: phone.messages("call")), phone.say(
        "call_done", id=phone.messages("call")[0]["id"], did="dialler")), daemon=True)
    answers.start()
    session._reply_to("Yes.", follow_up=True, timeline=FakeTimeline())
    assert said_by_then == [["Their number is 0191 498 0123. Shall I call them?", "Calling them."]]
    [asked] = phone.messages("call")
    assert asked["number"] == "01914980123"
    assert brain.tts.said[2:] == ["I can't call by myself yet. The number's in your phone app, ready to call."]


@pytest.mark.parametrize("over", [{"talked_over": True}, {"cut_in": "voice", "talked_over": True}])
def test_talked_over_nothing_is_called(brain, make_session, connect, monkeypatch, over):
    session, satellite, phone = _yes_to_a_call(brain, connect, make_session, monkeypatch)
    monkeypatch.setattr(session, "_say", lambda message, timeline=None, listen=False: over if listen else None)
    assert session._reply_to("Yes.", follow_up=True, timeline=FakeTimeline())[0] == over
    assert not phone.messages("call")


def test_a_phone_with_an_older_app_is_only_told_the_number(brain, make_session, connect, monkeypatch):
    session, satellite, phone = _yes_to_a_call(brain, connect, make_session, monkeypatch, app=7)
    assert brain.tts.said == ["Their number is 0191 498 0123."] and not phone.messages("call")


NUMBER_AND_QUESTION = "Their number is 0191 498 0123. Shall I call them?"


def _asked_to_call_in_a_conversation(brain, connect, make_session, monkeypatch, *texts):
    """
    An open conversation at the phone in which she has just offered to call. What Claude is asked after that is kept, each
    with whether it was an answer, and answered "Right."
    """
    brain.from_nova, brain.in_earshot = None, lambda name: []
    brain.open_conversation = OpenConversation(lambda: {"enabled": True, "idle_minutes": 5})
    satellite, phone = connect(name="phone", machine="phone", push_to_talk=True, app=8, conversations=True)
    session, asked = make_session(satellite), []
    monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: asked.append(text) or (
        {**_claude("Their number is 0191 498 0123."), "answers": True} if "number" in text else _claude("Right.")))
    called = []
    monkeypatch.setattr(satellite, "call", lambda number, name="": called.append(number) or "calling")
    brain.stt.texts = ["Let's talk.", "What's their number?", *texts]
    heard = _open_microphone(phone, after=1)
    running(session)
    phone.wake(said(), pressed=True)
    assert wait_for(lambda: phone.messages("listen"), seconds=TURNS)
    heard.put(said(before=0, after=2))
    assert wait_for(lambda: NUMBER_AND_QUESTION in brain.tts.said and len(phone.messages("listen")) == 2, seconds=TURNS)
    return session, phone, heard, asked, called


def test_in_a_conversation_a_yes_to_the_call_calls(brain, connect, make_session, monkeypatch):
    session, phone, heard, asked, called = _asked_to_call_in_a_conversation(brain, connect, make_session, monkeypatch, "Yes.")
    heard.put(said(before=0, after=2))
    assert wait_for(lambda: called, seconds=TURNS) and called == ["01914980123"]
    _ended(session)


@pytest.mark.parametrize("words, how", [
    ("Your change is ready. Shall I put it in?", {}), ("Your reminder: take the bins out.", {"ringing": True}),
    ("Homelab: the backup failed.", {}), ("Shall I restart the server?", {}), ("Shall I forget everything I know about you?", {}),
    (None, {"sound": "alarm_sound.wav", "ringing": True})])
def test_a_yes_after_anything_she_says_by_itself_isnt_to_the_call(brain, connect, make_session, monkeypatch, words, how):
    session, phone, heard, asked, called = _asked_to_call_in_a_conversation(brain, connect, make_session, monkeypatch, "Yes.")
    announcing, results = _announcing(session, words, **how)
    announcing.join(TURNS)
    assert results == [True] and called == []
    time.sleep(0.6)
    heard.put(said(before=0, after=2))
    # It goes to whatever the announcement asked, by Claude, who was told of that.
    assert wait_for(lambda: "Right." in brain.tts.said, seconds=TURNS)
    assert asked[-1] == "Yes." and called == []
    _ended(session)


def test_a_yes_after_a_routine_ran_by_itself_isnt_to_the_call(brain, connect, make_session, monkeypatch):
    session, phone, heard, asked, called = _asked_to_call_in_a_conversation(brain, connect, make_session, monkeypatch, "Yes.")
    routine = threading.Thread(target=session.run_routine, args=({"name": "evening", "steps": ["is the oven off"]},), daemon=True)
    routine.start()
    routine.join(TURNS)
    assert brain.tts.said[-1] == "Right."
    time.sleep(0.6)
    heard.put(said(before=0, after=2))
    assert wait_for(lambda: asked[-1] == "Yes.", seconds=TURNS)
    assert wait_for(lambda: brain.tts.said.count("Right.") == 2, seconds=TURNS) and called == []
    _ended(session)


def test_a_yes_to_a_question_which_was_stopped_half_way_calls_nothing(brain, make_session, connect, monkeypatch):
    # By Stop in Home Assistant, or at the phone as another app took the sound: he may not have heard the number.
    brain.from_nova, brain.in_earshot = None, lambda name: []
    # Or none of it, as the phone says of what it won't play in a call.
    for how in ("brain", "phone", "refused"):
        satellite, phone = connect(name="phone", machine="phone", push_to_talk=True, app=8)
        session = make_session(satellite)
        monkeypatch.setattr(session.llm, "process_query", lambda text, **kwargs: (
            {**_claude("Their number is 0191 498 0123."), "answers": True} if "number" in text else _claude("Right.")))
        phone.held = {1}

        def stop():
            wait_for(lambda: phone.messages("stream_end"))
            if how == "brain":
                session.stop_what_rings_and_speaks()
            else:
                phone.say("played", id=phone.messages("play_stream")[0]["id"], stopped=how == "phone",
                          position=500 if how == "phone" else 0)
        threading.Thread(target=stop, daemon=True).start()
        session._reply_to("What's their number?", follow_up=False, timeline=FakeTimeline())
        session._reply_to("Yes.", follow_up=True, timeline=FakeTimeline())
        assert brain.tts.said[-1] == "Right." and not phone.messages("call")


@pytest.mark.parametrize("drive, calls", [(None, False), ("car", True)])
def test_a_yes_said_as_another_satellite_beside_it_speaks_may_be_to_that(brain, make_session, connect, monkeypatch, drive, calls):
    session, satellite, phone = _yes_to_a_call(brain, connect, make_session, monkeypatch, **({"drive": drive} if drive else {}))
    kitchen = make_session(connect("kitchen", "kitchen-pi.local")[0])
    brain.in_earshot = lambda name: [session, kitchen]
    monkeypatch.setattr(satellite, "call", lambda number, name="": called.append(number) or "calling")
    called = []
    kitchen._say("Shall I put the washing on?")
    session._reply_to("Yes.", follow_up=True, timeline=FakeTimeline())
    # Out on a drive it hears nothing of the house.
    assert bool(called) is calls
