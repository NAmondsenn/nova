"""
Protocol Test
Checks messages between a Pi and the backend arrive as they were sent, and that
anything which isn't a message is refused rather than read on for ever.
"""

import gc
import io
import itertools
import json
import logging
import socket
import threading
import weakref
from pathlib import Path

import pytest

from voice_assistant import protocol
from voice_assistant.machine import MACHINES


def test_a_message_and_its_audio_arrive_as_sent():
    stream = io.BytesIO()
    protocol.send(stream, "audio", b"\x01\x02\x03\x04")
    protocol.send(stream, "text", text="Pause")
    stream.seek(0)

    assert protocol.receive(stream) == ({"type": "audio", "bytes": 4}, b"\x01\x02\x03\x04")
    assert protocol.receive(stream) == ({"type": "text", "text": "Pause"}, b"")


def test_a_message_can_carry_a_field_named_kind():
    # As play_stream, play_sound, silence and allow all do.
    stream = io.BytesIO()
    protocol.send(stream, "silence", kind="announcement")
    stream.seek(0)

    assert protocol.receive(stream) == ({"type": "silence", "kind": "announcement"}, b"")


@pytest.mark.parametrize("sent", [
    b'{"type": "ping"',
    b"not a message\n",
    b'["ping"]\n',
    b'{"kind": "ping"}\n',
    b'{"type": "audio", "bytes": 999999999}\n',
    b'{"type": "audio", "bytes": -1}\n',
    b'{"type": "audio", "bytes": true}\n',
])
def test_what_isnt_a_message_is_refused(sent):
    with pytest.raises(protocol.ProtocolError):
        protocol.receive(io.BytesIO(sent))


def test_a_line_too_long_to_be_a_message_isnt_read_to_the_end():
    stream = io.BytesIO(b"x" * 100000 + b"\n")
    with pytest.raises(protocol.ProtocolError):
        protocol.receive(stream)
    assert stream.tell() <= protocol.MAX_LINE + 1


def test_the_other_side_going_is_told_apart_from_a_bad_message():
    with pytest.raises(ConnectionError):
        protocol.receive(io.BytesIO(b""))
    # Gone part way through the audio it said was coming.
    with pytest.raises(ConnectionError):
        protocol.receive(io.BytesIO(b'{"type": "audio", "bytes": 4}\n\x01\x02'))


def _handshake(satellite_password, brain_passwords, name="bedroom", **speaker):
    """Runs both sides over a socket pair, returning what each gave or raised, and what the brain sent."""
    near, far = socket.socketpair()
    near.settimeout(5)
    far.settimeout(5)
    satellite_stream = near.makefile("rwb")
    brain_stream = far.makefile("rwb")
    outcome = {}
    sent = []

    class Recording:
        """Notes each message the brain sends."""

        def write(self, data):
            sent.append(json.loads(data.split(b"\n")[0])["type"])
            return brain_stream.write(data)

        def __getattr__(self, attribute):
            return getattr(brain_stream, attribute)

    def run(side, function):
        try:
            outcome[side] = function()
        except Exception as e:
            outcome[side] = e
        finally:
            # Hangs up as a caller would, since the makefile keeps the socket open otherwise.
            (near if side == "satellite" else far).shutdown(socket.SHUT_RDWR)

    threads = [
        threading.Thread(target=run, args=("satellite", lambda: protocol.greet(
            satellite_stream, name, "home-assistant", satellite_password, 48000, False, **speaker))),
        threading.Thread(target=run, args=("brain", lambda: protocol.admit(Recording(), brain_passwords.get))),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    return outcome, sent


PASSWORD = "correct-horse-battery-staple"


def test_the_handshake_admits_a_satellite_which_knows_its_password():
    outcome, sent = _handshake(PASSWORD, {"bedroom": PASSWORD})

    assert outcome["brain"] == {"name": "bedroom", "hostname": "home-assistant",
                                "sample_rate": 48000, "unclean": False, "speaker": None,
                                "push_to_talk": False, "machine": None, "saves_notes": False,
                                "media_controls": False, "opens": False, "system_volume": False,
                                "approves": False, "conversations": False, "fresh": False,
                                "slept": False, "wake_word": None, "wake_stand_in": False,
                                "checks_voice": None,
                                "feishin": False, "app": None, "drive": None, "version": None,
                                "updates": False,
                                "update_format": None, "nonces": outcome["brain"]["nonces"]}
    assert len(outcome["brain"]["nonces"]) == 2
    assert outcome["satellite"] == outcome["brain"]["nonces"]
    assert sent == ["challenge", "ready"]


def _admitted(**fields):
    """
    What admit gives back for a hello of the bedroom's with these fields as well, sent
    by hand - for what no satellite of today's would send. The password is right.
    """
    near, far = socket.socketpair()
    near.settimeout(5)
    far.settimeout(5)
    brain_stream, satellite_stream = far.makefile("rwb"), near.makefile("rwb")
    outcome = {}

    def brain():
        try:
            outcome["brain"] = protocol.admit(brain_stream, {"bedroom": PASSWORD}.get)
        except Exception as e:
            outcome["brain"] = e

    thread = threading.Thread(target=brain)
    thread.start()
    nonce = "0" * 32
    protocol.send(satellite_stream, "hello", name="bedroom", hostname="h", sample_rate=48000,
                  unclean=False, nonce=nonce, **fields)
    challenge, _ = protocol.receive(satellite_stream)
    protocol.send(satellite_stream, "proof",
                  proof=protocol.proof(PASSWORD, "satellite", challenge["nonce"], nonce))
    assert protocol.receive(satellite_stream)[0]["type"] == "ready"
    thread.join(5)
    near.close()
    far.close()
    return outcome["brain"]


def _hello_sent(**fields):
    """The hello greet sends, which nothing answers, so greet goes on to fail when its socket closes."""
    near, far = socket.socketpair()
    near.settimeout(5)
    far.settimeout(5)
    satellite_stream, brain_stream = near.makefile("rwb"), far.makefile("rwb")

    def satellite():
        try:
            protocol.greet(satellite_stream, "pc", "desktop", PASSWORD, 48000, False, **fields)
        except (OSError, protocol.ProtocolError):
            pass

    thread = threading.Thread(target=satellite)
    thread.start()
    try:
        return protocol.receive(brain_stream)[0]
    finally:
        near.shutdown(socket.SHUT_RDWR)
        thread.join(5)
        for closing in (brain_stream, satellite_stream, near, far):
            closing.close()


def test_hello_says_push_to_talk_only_when_it_is():
    assert _hello_sent(push_to_talk=True)["push_to_talk"] is True
    assert "push_to_talk" not in _hello_sent()
    assert "push_to_talk" not in _hello_sent(push_to_talk=False)


def test_admit_reads_push_to_talk():
    assert _admitted(push_to_talk=True)["push_to_talk"] is True
    assert _admitted()["push_to_talk"] is False
    assert _admitted(push_to_talk=False)["push_to_talk"] is False


def test_hello_says_the_machine_and_notes():
    hello = _hello_sent(machine="pc", saves_notes=True)
    assert hello["machine"] == "pc" and hello["saves_notes"] is True
    admitted = _admitted(machine="pc", saves_notes=True)
    assert admitted["machine"] == "pc" and admitted["saves_notes"] is True


def test_hello_leaves_them_out_when_unknown():
    # So an old brain, which has never heard of either, is sent just the hello it always was.
    for hello in (_hello_sent(), _hello_sent(machine=None, saves_notes=False)):
        assert "machine" not in hello and "saves_notes" not in hello
    # A machine which saves no notes still says what it is.
    hello = _hello_sent(machine="pi")
    assert hello["machine"] == "pi" and "saves_notes" not in hello


@pytest.mark.parametrize("machine", [5, "toaster", "", None, True, ["pc"], "PC"],
                         ids=["number", "unknown kind", "empty", "null", "true", "list", "capitals"])
def test_odd_machine_or_notes_values_are_unknown_not_refused(machine):
    # An extra, like the speaker: never the reason a satellite can't connect.
    admitted = _admitted(machine=machine, saves_notes="yes")
    assert admitted["machine"] is None and admitted["saves_notes"] is False
    for saves_notes in (1, 0, None, "true", ["x"]):
        assert _admitted(saves_notes=saves_notes)["saves_notes"] is False


def test_every_machine_the_brain_knows_is_admitted():
    for machine in MACHINES:
        assert _admitted(machine=machine)["machine"] == machine


def test_old_hello_is_still_admitted():
    admitted = _admitted()
    assert admitted["machine"] is None and admitted["saves_notes"] is False


@pytest.mark.parametrize("said", ["yes", 1, 0, None, ["x"]], ids=["text", "one", "zero", "null", "list"])
def test_a_hello_whose_push_to_talk_isnt_true_or_false_is_refused(said):
    near, far = socket.socketpair()
    far.settimeout(1)
    satellite_stream, brain_stream = near.makefile("rwb"), far.makefile("rwb")
    try:
        protocol.send(satellite_stream, "hello", name="bedroom", hostname="h", sample_rate=48000,
                      unclean=False, nonce="0" * 32, push_to_talk=said)
        with pytest.raises(protocol.ProtocolError):
            protocol.admit(brain_stream, {"bedroom": PASSWORD}.get)
    finally:
        for closing in (brain_stream, satellite_stream, near, far):
            closing.close()


def test_hello_says_fresh_only_for_a_satellite_which_has_only_just_started():
    assert _hello_sent(fresh=True)["fresh"] is True
    assert "fresh" not in _hello_sent()
    assert "fresh" not in _hello_sent(fresh=False)


def test_admit_reads_whether_a_hello_is_the_satellites_first_since_it_started():
    # An old satellite says nothing, so it is never played the ready sound.
    assert _admitted()["fresh"] is False
    assert _admitted(fresh=True)["fresh"] is True
    assert _admitted(fresh=False)["fresh"] is False


@pytest.mark.parametrize("said", ["yes", 1, 0, None, ["x"]], ids=["text", "one", "zero", "null", "list"])
def test_a_fresh_which_isnt_true_or_false_is_taken_as_absent(said):
    # Only an extra, so it never keeps a satellite out.
    assert _admitted(fresh=said)["fresh"] is False


def test_hello_says_slept_only_for_a_satellite_whose_computer_has_slept():
    assert _hello_sent(slept=True)["slept"] is True
    # Left out otherwise, so the hello of a satellite which stayed awake is as it was.
    assert "slept" not in _hello_sent()
    assert "slept" not in _hello_sent(slept=False)


def test_admit_reads_whether_the_satellites_computer_slept():
    # An old satellite says nothing, and is taken to have been awake all along.
    assert _admitted()["slept"] is False
    assert _admitted(slept=True)["slept"] is True
    assert _admitted(slept=False)["slept"] is False


@pytest.mark.parametrize("said", ["yes", 1, 0, None, ["x"]], ids=["text", "one", "zero", "null", "list"])
def test_a_slept_which_isnt_true_or_false_is_taken_as_absent(said):
    # Only an extra, so it never keeps a satellite out.
    assert _admitted(slept=said)["slept"] is False


def test_hello_says_what_the_satellite_listens_for_only_when_it_listens_for_a_wake_word():
    hello = _hello_sent(wake_word="Hey Jarvis", wake_stand_in=True)
    assert (hello["wake_word"], hello["wake_stand_in"]) == ("Hey Jarvis", True)
    # A stand-in is said only when it is one.
    assert _hello_sent(wake_word="Alexa")["wake_word"] == "Alexa"
    assert "wake_stand_in" not in _hello_sent(wake_word="Alexa")
    # Left out by one pressed to talk, so its hello is as it was.
    assert "wake_word" not in _hello_sent() and "wake_stand_in" not in _hello_sent()
    # Never a stand-in for nothing.
    assert "wake_stand_in" not in _hello_sent(wake_stand_in=True)


def test_admit_reads_what_the_satellite_listens_for():
    # An old satellite says nothing, and the brain goes by its own wake word for it.
    assert (_admitted()["wake_word"], _admitted()["wake_stand_in"]) == (None, False)
    admitted = _admitted(wake_word="Hey Jarvis", wake_stand_in=True)
    assert (admitted["wake_word"], admitted["wake_stand_in"]) == ("Hey Jarvis", True)
    assert _admitted(wake_word="Alexa")["wake_stand_in"] is False
    # Up to 64 characters, of any language.
    assert _admitted(wake_word="Hé Zoë")["wake_word"] == "Hé Zoë"
    assert _admitted(wake_word="x" * 64)["wake_word"] == "x" * 64


@pytest.mark.parametrize("said", ["x" * 65, 7, "", "   ", None, True, ["Hey Nova"], "Hey\nNova", "Hey\x00Nova"],
                         ids=["long", "number", "empty", "spaces", "null", "true", "list", "newline", "control"])
def test_a_wake_word_which_cant_be_one_is_taken_as_not_said(said):
    # Only an extra, shown on the page and taken off the front of what's heard, so it never
    # keeps a satellite out - and with no wake word there's nothing to be a stand-in.
    admitted = _admitted(wake_word=said, wake_stand_in=True)
    assert (admitted["wake_word"], admitted["wake_stand_in"]) == (None, False)


def test_hello_says_whether_a_voice_check_is_loaded_only_for_a_satellite_which_could_have_one():
    assert _hello_sent(checks_voice=True)["checks_voice"] is True
    # Said when there's none too, which isn't the same as a satellite from before this was said.
    assert _hello_sent(checks_voice=False)["checks_voice"] is False
    # Left out by one pressed to talk, which checks no voice.
    assert "checks_voice" not in _hello_sent()


def test_admit_reads_whether_the_satellite_has_a_voice_check():
    assert _admitted()["checks_voice"] is None
    assert _admitted(checks_voice=True)["checks_voice"] is True
    assert _admitted(checks_voice=False)["checks_voice"] is False


@pytest.mark.parametrize("said", ["yes", 1, 0, ["x"]], ids=["text", "one", "zero", "list"])
def test_a_voice_check_which_isnt_true_or_false_is_taken_as_not_said(said):
    # Only an extra, so it never keeps a satellite out.
    assert _admitted(checks_voice=said)["checks_voice"] is None


@pytest.mark.parametrize("said", ["yes", 1, None, ["x"]], ids=["text", "one", "null", "list"])
def test_a_stand_in_which_isnt_true_or_false_is_taken_as_not_one(said):
    admitted = _admitted(wake_word="Hey Jarvis", wake_stand_in=said)
    assert (admitted["wake_word"], admitted["wake_stand_in"]) == ("Hey Jarvis", False)


def test_hello_says_media_controls_only_when_there_are_some():
    assert _hello_sent(media_controls=True)["media_controls"] is True
    assert "media_controls" not in _hello_sent()
    assert "media_controls" not in _hello_sent(media_controls=False)


def test_admit_reads_media_controls():
    assert _admitted(media_controls=True)["media_controls"] is True
    assert _admitted()["media_controls"] is False
    assert _admitted(media_controls=False)["media_controls"] is False


@pytest.mark.parametrize("said", ["yes", 1, 0, None, ["x"]], ids=["text", "one", "zero", "null", "list"])
def test_a_hello_whose_media_controls_isnt_true_or_false_is_refused(said):
    near, far = socket.socketpair()
    far.settimeout(1)
    satellite_stream, brain_stream = near.makefile("rwb"), far.makefile("rwb")
    try:
        protocol.send(satellite_stream, "hello", name="bedroom", hostname="h", sample_rate=48000,
                      unclean=False, nonce="0" * 32, media_controls=said)
        with pytest.raises(protocol.ProtocolError):
            protocol.admit(brain_stream, {"bedroom": PASSWORD}.get)
    finally:
        for closing in (brain_stream, satellite_stream, near, far):
            closing.close()


@pytest.mark.parametrize("nonce", ["z" * 32, "0" * 31 + "g", " " * 32, "0x" + "0" * 30, "\u0660" * 32, "0" * 31, "0" * 33],
                         ids=["letters", "one letter", "spaces", "0x", "arabic-indic digits", "short", "long"])
def test_a_hello_whose_nonce_isnt_32_hex_digits_is_refused(nonce):
    near, far = socket.socketpair()
    far.settimeout(1)
    satellite_stream, brain_stream = near.makefile("rwb"), far.makefile("rwb")
    try:
        protocol.send(satellite_stream, "hello", name="bedroom", hostname="h", sample_rate=48000,
                      unclean=False, nonce=nonce)
        with pytest.raises(protocol.ProtocolError):
            protocol.admit(brain_stream, {"bedroom": PASSWORD}.get)
    finally:
        for closing in (brain_stream, satellite_stream, near, far):
            closing.close()


def test_a_satellite_says_its_spotify_speaker():
    outcome, sent = _handshake(PASSWORD, {"bedroom": PASSWORD}, speaker="Bedroom Pi")

    assert outcome["brain"]["speaker"] == "Bedroom Pi"
    assert outcome["satellite"] == outcome["brain"]["nonces"]
    assert sent == ["challenge", "ready"]


def test_hello_opens_and_volume_sent_only_when_true():
    hello = _hello_sent(opens=True, system_volume=True)
    assert hello["opens"] is True and hello["system_volume"] is True
    for hello in (_hello_sent(), _hello_sent(opens=False, system_volume=False)):
        assert "opens" not in hello and "system_volume" not in hello


def test_admit_reads_opens_and_volume():
    admitted = _admitted(opens=True, system_volume=True)
    assert admitted["opens"] is True and admitted["system_volume"] is True
    admitted = _admitted()
    assert admitted["opens"] is False and admitted["system_volume"] is False


def test_approves_goes_in_the_hello_only_when_true():
    assert _hello_sent(approves=True)["approves"] is True
    for hello in (_hello_sent(), _hello_sent(approves=False)):
        assert "approves" not in hello


def test_admit_reads_approves_and_a_nonsense_one_as_false(caplog):
    assert _admitted(approves=True)["approves"] is True
    assert _admitted()["approves"] is False
    with caplog.at_level(logging.WARNING):
        admitted = _admitted(approves="yes")
    # The satellite is let in all the same.
    assert admitted["approves"] is False and admitted["name"] == "bedroom"
    assert len([r for r in caplog.records if "approves" in r.getMessage()]) == 1


def test_admit_bad_opens_is_false_not_refused():
    # An extra, like saves_notes: never the reason a satellite can't connect.
    for said in ("yes", 1, 0, None, ["x"]):
        admitted = _admitted(opens=said, system_volume=said)
        assert admitted["opens"] is False and admitted["system_volume"] is False


def test_hello_conversations_sent_only_when_true():
    assert _hello_sent(conversations=True)["conversations"] is True
    for hello in (_hello_sent(), _hello_sent(conversations=False)):
        assert "conversations" not in hello


def test_admit_reads_conversations_and_a_bad_one_is_false_not_refused():
    assert _admitted(conversations=True)["conversations"] is True
    assert _admitted()["conversations"] is False
    for said in ("yes", 1, 0, None, ["x"]):
        assert _admitted(conversations=said)["conversations"] is False


def test_hello_feishin_flag_defaults_false():
    # Sent only when true, so the hello of a satellite which can't drive Feishin is as it was.
    assert _hello_sent(feishin=True)["feishin"] is True
    for hello in (_hello_sent(), _hello_sent(feishin=False)):
        assert "feishin" not in hello
    assert _admitted()["feishin"] is False
    assert _admitted(feishin=True)["feishin"] is True
    # An extra, so a nonsense one is False and never the reason a satellite can't connect.
    for said in ("yes", 1, 0, None, ["x"]):
        assert _admitted(feishin=said)["feishin"] is False


def test_admit_reads_the_number_of_a_phones_app():
    assert _admitted(app=3)["app"] == 3
    assert _admitted()["app"] is None


@pytest.mark.parametrize("said", [0, -1, 1.5, True, "2", None, [1], {}])
def test_an_app_number_which_makes_no_sense_is_unknown_not_refused(said):
    # A phone is let in whatever its app says of itself: Nova must be there to tell him to get the newer one.
    assert _admitted(app=said)["app"] is None


@pytest.mark.parametrize("drive", ["car", "walk"])
def test_a_phone_says_which_drive_it_is_on(drive):
    assert _admitted(machine="phone", drive=drive)["drive"] == drive
    assert _admitted(machine="phone")["drive"] is None


@pytest.mark.parametrize("machine", ["pc", "mac", "pi", "linux", None, "toaster"])
def test_a_computer_which_says_drive_is_taken_as_not_having_said_it(machine, caplog):
    # It would be out of the house, where the user is not: a "stop" there would no longer reach the room.
    said = {} if machine is None else {"machine": machine}
    plain, driving = _admitted(**said), _admitted(**said, drive="car")
    for admitted in (plain, driving):
        admitted.pop("nonces")
    assert driving == plain and driving["drive"] is None
    assert "is on a drive" in caplog.text


@pytest.mark.parametrize("said", ["bus", "", "Car", 1, True, ["car"], {"car": 1}])
def test_a_drive_which_isnt_one_is_taken_as_not_said(said):
    assert _admitted(machine="phone", drive=said)["drive"] is None


def _feishin_state(**changes):
    """Feishin's state as a satellite would send it, with these changed."""
    state = {"song": {"id": "s1", "title": "Song", "artist": "Artist", "album": "Album", "duration": 215.5},
             "playing": True, "position": 12.25, "volume": 40, "shuffle": False, "repeat": "off",
             "queue": ["s0", "s1", "s2"], "index": 1, "start": 4, "length": 20}
    state.update(changes)
    return state


def test_parse_feishin_state_accepts_the_full_shape():
    state = _feishin_state()
    assert protocol.parse_feishin_state(state) == state
    # Nothing playing: no song, an empty queue.
    nothing = _feishin_state(song=None, playing=False, position=0, queue=[], index=0, start=0, length=0)
    assert protocol.parse_feishin_state(nothing) == nothing
    # A window at the very end of a long queue, and one of the most ids a state may carry.
    end = _feishin_state(start=17, length=20)
    assert protocol.parse_feishin_state(end) == end
    full = _feishin_state(queue=[f"s{n}" for n in range(protocol.FEISHIN_WINDOW)], index=99, start=0,
                          length=protocol.FEISHIN_WINDOW)
    assert protocol.parse_feishin_state(full) == full
    # Whole numbers where a satellite's JSON had them, and every repeat mode.
    for mode in ("off", "track", "all"):
        assert protocol.parse_feishin_state(_feishin_state(repeat=mode, position=3, volume=0))["repeat"] == mode
    assert protocol.parse_feishin_state(_feishin_state(volume=100))["volume"] == 100
    # Feishin says its volume only once it changes, so until then it isn't known.
    assert protocol.parse_feishin_state(_feishin_state(volume=None))["volume"] is None
    # What it keeps is a copy of what it took, without anything extra.
    parsed = protocol.parse_feishin_state(dict(state, extra="x", song=dict(state["song"], extra="y")))
    assert parsed == state


@pytest.mark.parametrize("changes", [
    {"position": "12"},
    {"position": True},
    {"position": -1},
    {"position": float("nan")},
    {"index": 3},
    {"index": -1},
    {"index": "1"},
    {"index": True},
    {"queue": [], "index": 1},
    {"start": -1},
    {"start": "4"},
    {"start": True},
    {"start": 4.0},
    {"length": 6},
    {"length": -1},
    {"length": "20"},
    {"length": True},
    {"length": None},
    {"queue": [], "index": 0, "start": 0, "length": -1},
    {"queue": [f"s{n}" for n in range(protocol.FEISHIN_WINDOW + 1)], "index": 0, "start": 0, "length": 500},
    {"repeat": "forever"},
    {"repeat": None},
    {"playing": 1},
    {"shuffle": "no"},
    {"volume": 101},
    {"volume": -1},
    {"volume": "40"},
    {"volume": True},
    {"queue": "s1"},
    {"queue": ["s0", 1, "s2"]},
    {"queue": None},
    {"song": "Song"},
    {"song": {"id": "s1", "title": "Song", "artist": "Artist", "album": "Album"}},
    {"song": {"id": "", "title": "Song", "artist": "Artist", "album": "Album", "duration": 1}},
    {"song": {"id": "s1", "title": 5, "artist": "Artist", "album": "Album", "duration": 1}},
    {"song": {"id": "s1", "title": "Song", "artist": "Artist", "album": "Album", "duration": "1"}},
    {"song": {"id": "s1", "title": "Song", "artist": "Artist", "album": "Album", "duration": -1}},
])
def test_parse_feishin_state_rejects_bad_types(changes):
    assert protocol.parse_feishin_state(_feishin_state(**changes)) is None


def test_parse_feishin_state_rejects_what_is_not_a_state():
    for raw in (None, "state", 5, [], {}, {"song": None}):
        assert protocol.parse_feishin_state(raw) is None
    missing = _feishin_state()
    del missing["queue"]
    assert protocol.parse_feishin_state(missing) is None
    for key in ("start", "length"):
        missing = _feishin_state()
        del missing[key]
        assert protocol.parse_feishin_state(missing) is None


def test_feishin_actions_are_the_agreed_ones():
    assert protocol.FEISHIN_ACTIONS == ("play_songs", "add_songs", "pause", "resume", "next", "previous", "jump",
                                        "seek", "volume", "shuffle", "repeat")
    assert protocol.FEISHIN_CHUNK == 100 and protocol.FEISHIN_WINDOW == 100


def test_a_hello_without_a_speaker_still_connects():
    # As an older satellite's has none - and one which doesn't make sense is only
    # left out, never the reason a satellite can't connect.
    assert _admitted()["speaker"] is None
    for speaker in ("x" * 200, 7, "", None, True, ["Bedroom Pi"], "Bedroom\nPi", "Bedroom\x00Pi"):
        admitted = _admitted(speaker=speaker)
        # The nonces are fresh each time, and have their own test.
        assert len(admitted.pop("nonces")) == 2
        assert admitted == {"name": "bedroom", "hostname": "h", "sample_rate": 48000,
                                              "unclean": False, "speaker": None, "push_to_talk": False,
                                              "machine": None, "saves_notes": False,
                                              "media_controls": False, "opens": False,
                                              "system_volume": False, "approves": False,
                                              "conversations": False, "fresh": False, "slept": False,
                                              "wake_word": None, "wake_stand_in": False, "checks_voice": None,
                                              "feishin": False, "app": None, "drive": None, "version": None, "updates": False,
                                              "update_format": None}
    # Up to 64 characters, of any language.
    assert _admitted(speaker="x" * 64)["speaker"] == "x" * 64
    assert _admitted(speaker="Cuisine de Zoë")["speaker"] == "Cuisine de Zoë"


@pytest.mark.parametrize("separator", ["\u2028", "\u2029"], ids=["line separator", "paragraph separator"])
def test_a_speaker_with_a_line_or_paragraph_separator_is_left_out(separator):
    # Neither is a control character, but each ends a line as a newline does.
    assert _admitted(speaker=f"Bedroom{separator}Pi")["speaker"] is None
    # While the spaces which don't end a line still do for a name: "Bedroom Pi", and a non-breaking one.
    assert _admitted(speaker="Bedroom\u00a0Pi")["speaker"] == "Bedroom\u00a0Pi"


def test_a_speaker_left_out_is_logged(caplog):
    # So falling back to the brain's own speaker name can be told from the journal,
    # not only heard as "I can't find the Voice-Assistant speaker" - shown as ascii()
    # and cut short, so a hello can't write lines of its own into the journal.
    with caplog.at_level("WARNING", logger="voice_assistant.protocol"):
        _admitted(speaker="Bedroom\nPi" + "x" * 200)
    (record,) = caplog.records
    assert "Bedroom\\nPi" in record.getMessage() and "\n" not in record.getMessage()
    assert "x" * 100 not in record.getMessage()

    caplog.clear()
    with caplog.at_level("WARNING", logger="voice_assistant.protocol"):
        _admitted()
        _admitted(speaker="Bedroom Pi")
    # Nothing for a hello without one, as an older satellite's, or a good one.
    assert caplog.records == []


def test_an_old_brain_ignores_the_speaker():
    # A brain from before speakers were said lets in a satellite which says one, as
    # admit has always let in a hello with fields it doesn't know - which this checks
    # still holds, so either end can be updated first.
    admitted = _admitted(speaker="Bedroom Pi", colour="blue")
    assert admitted["name"] == "bedroom" and "colour" not in admitted


def test_a_wrong_password_is_refused():
    outcome, sent = _handshake("some-other-password-entirely", {"bedroom": PASSWORD})

    # The satellite finds the brain's proof wrong, and hangs up before giving one of its own.
    assert isinstance(outcome["satellite"], protocol.Refused)
    assert not isinstance(outcome["brain"], dict)
    assert sent == ["challenge"]


def test_the_brain_refuses_a_proof_which_is_wrong():
    near, far = socket.socketpair()
    near.settimeout(5)
    far.settimeout(5)
    brain_stream, satellite_stream = far.makefile("rwb"), near.makefile("rwb")
    outcome = []

    def brain():
        # Kept, as nothing raised in a thread is seen by the test.
        try:
            outcome.append(protocol.admit(brain_stream, {"bedroom": PASSWORD}.get))
        except Exception as e:
            outcome.append(e)

    thread = threading.Thread(target=brain)
    try:
        protocol.send(satellite_stream, "hello", name="bedroom", hostname="h", sample_rate=48000,
                      unclean=True, nonce="0" * 32)
        thread.start()
        challenge, _ = protocol.receive(satellite_stream)
        # Replies with the proof the brain itself gave, which is for the wrong role.
        protocol.send(satellite_stream, "proof", proof=challenge["proof"])

        assert protocol.receive(satellite_stream)[0]["type"] == "refused"
        thread.join(5)
        assert not thread.is_alive()
        assert len(outcome) == 1 and isinstance(outcome[0], protocol.Refused)
    finally:
        for closing in (brain_stream, satellite_stream, near, far):
            closing.close()


def test_a_brain_which_cant_prove_the_password_is_refused():
    outcome, sent = _handshake(PASSWORD, {"bedroom": "some-other-password-entirely"})

    assert isinstance(outcome["satellite"], protocol.Refused)
    # The satellite hung up without proving anything, so the brain never got a proof.
    assert not isinstance(outcome["brain"], dict)
    assert sent == ["challenge"]


def test_an_unknown_satellite_is_refused():
    outcome, sent = _handshake(PASSWORD, {"bedroom": PASSWORD}, name="kitchen")

    assert isinstance(outcome["brain"], protocol.Refused)
    assert isinstance(outcome["satellite"], protocol.Refused)
    assert sent == ["refused"]


def test_the_satellite_can_tell_a_wrong_password_from_a_name_the_brain_doesnt_know():
    # Both were one refusal to it, worded as the brain's fault, so nothing it showed or
    # logged could say which of its own two settings to put right.
    outcome, sent = _handshake("some-other-password-entirely", {"bedroom": PASSWORD})
    assert isinstance(outcome["satellite"], protocol.WrongPassword)
    assert str(outcome["satellite"]) == "This satellite's password isn't the one the brain has for it"

    outcome, sent = _handshake(PASSWORD, {"bedroom": PASSWORD}, name="kitchen")
    assert isinstance(outcome["satellite"], protocol.UnknownSatellite)
    assert str(outcome["satellite"]) == "The brain doesn't know a satellite called kitchen"
    # Each is still a refusal, to whoever only asks that.
    assert issubclass(protocol.WrongPassword, protocol.Refused)
    assert issubclass(protocol.UnknownSatellite, protocol.Refused)


@pytest.mark.parametrize("answer, refusal", [("refused", protocol.UnknownSatellite),
                                             ("challenge", protocol.WrongPassword)])
def test_a_refusal_holds_on_to_nothing_once_it_is_let_go(answer, refusal):
    # One kept by the frame it was raised through kept that frame, and the connection in it,
    # until the collector next ran: a satellite which had closed its socket on a refusal had
    # not yet hung up, as far as the brain could tell.
    near, far = socket.socketpair()
    near.settimeout(5)
    brain_stream, satellite_stream = far.makefile("rwb"), near.makefile("rwb")
    # The brain's answer, waiting before the hello is even sent: a refusal of the name, or a
    # proof which no password makes.
    protocol.send(brain_stream, answer, nonce="1" * 32, proof="0" * 64)
    gc.disable()
    try:
        try:
            protocol.greet(satellite_stream, "bedroom", "h", PASSWORD, 48000, False)
        except refusal as e:
            raised = weakref.ref(e)
        assert raised() is None
    finally:
        gc.enable()
        for closing in (brain_stream, satellite_stream, near, far):
            closing.close()


def test_a_brain_which_refuses_the_satellites_proof_is_a_wrong_password_too():
    near, far = socket.socketpair()
    near.settimeout(5)
    far.settimeout(5)
    brain_stream, satellite_stream = far.makefile("rwb"), near.makefile("rwb")
    outcome = []

    def satellite():
        # Kept, as nothing raised in a thread is seen by the test.
        try:
            outcome.append(protocol.greet(satellite_stream, "bedroom", "h", PASSWORD, 48000, False))
        except Exception as e:
            outcome.append(e)

    thread = threading.Thread(target=satellite)
    try:
        thread.start()
        hello, _ = protocol.receive(brain_stream)
        # A brain which knows the password, so the satellite goes on to prove it - and is refused.
        protocol.send(brain_stream, "challenge", nonce="1" * 32,
                      proof=protocol.proof(PASSWORD, "brain", hello["nonce"], "1" * 32))
        assert protocol.receive(brain_stream)[0]["type"] == "proof"
        protocol.send(brain_stream, "refused")
        thread.join(5)
        assert not thread.is_alive()
        assert len(outcome) == 1 and isinstance(outcome[0], protocol.WrongPassword)
    finally:
        for closing in (brain_stream, satellite_stream, near, far):
            closing.close()


def test_a_handshake_told_not_to_prove_stops_once_the_brain_has_proved_the_password():
    # A check of the password at set-up: knowing the brain has the same one is the answer, and
    # going on would make the check a connected satellite, in place of one already there.
    outcome, sent = _handshake(PASSWORD, {"bedroom": PASSWORD}, prove=False)

    assert len(outcome["satellite"]) == 2
    # The brain was given no proof, so let nothing in.
    assert not isinstance(outcome["brain"], dict)
    assert sent == ["challenge"]


def test_a_handshake_told_not_to_prove_still_tells_a_wrong_password_from_an_unknown_name():
    outcome, _ = _handshake("some-other-password-entirely", {"bedroom": PASSWORD}, prove=False)
    assert isinstance(outcome["satellite"], protocol.WrongPassword)

    outcome, _ = _handshake(PASSWORD, {"bedroom": PASSWORD}, name="kitchen", prove=False)
    assert isinstance(outcome["satellite"], protocol.UnknownSatellite)


def test_a_proof_depends_on_who_gives_it():
    assert protocol.proof(PASSWORD, "brain", "a", "b") != protocol.proof(PASSWORD, "satellite", "a", "b")
    assert protocol.proof(PASSWORD, "brain", "a", "b") != protocol.proof(PASSWORD, "brain", "b", "a")


def test_hello_says_the_version_always_and_updates_only_with_a_format():
    hello = _hello_sent(version="a" * 40, update_format="bundle")
    assert hello["version"] == "a" * 40
    assert hello["updates"] is True
    assert hello["update_format"] == "bundle"
    # So a brain from before updates is sent the hello it always was.
    # A satellite which can't update itself still says its commit.
    hello = _hello_sent(version="a" * 40)
    assert hello["version"] == "a" * 40
    assert "updates" not in hello and "update_format" not in hello
    admitted = _admitted(version="a" * 40)
    assert admitted["version"] == "a" * 40
    assert admitted["updates"] is False and admitted["update_format"] is None
    for hello in (_hello_sent(update_format="zip"), _hello_sent()):
        assert "version" not in hello and "updates" not in hello and "update_format" not in hello


def test_admit_reads_the_version_and_format():
    admitted = _admitted(version="b" * 40, updates=True, update_format="zip")
    assert admitted["version"] == "b" * 40
    assert admitted["updates"] is True
    assert admitted["update_format"] == "zip"
    admitted = _admitted()
    assert admitted["version"] is None and admitted["updates"] is False
    assert admitted["update_format"] is None


@pytest.mark.parametrize("fields, version, updates", [
    ({"version": "A" * 40, "updates": True, "update_format": "zip"}, None, False),
    ({"version": "a" * 39, "updates": True, "update_format": "zip"}, None, False),
    ({"version": 123, "updates": True, "update_format": "zip"}, None, False),
    ({"version": "a" * 40, "updates": True, "update_format": "tar"}, "a" * 40, False),
], ids=["capitals", "too short", "number", "unknown format"])
def test_admit_takes_a_nonsense_version_or_format_as_none_not_refused(fields, version, updates):
    admitted = _admitted(**fields)
    assert admitted["version"] == version
    assert admitted["updates"] is updates
    assert admitted["update_format"] == (None if fields["update_format"] == "tar" else "zip")


def test_both_sides_get_the_same_nonces():
    outcome, _ = _handshake(PASSWORD, {"bedroom": PASSWORD})
    satellite_nonces = outcome["satellite"]
    assert satellite_nonces == outcome["brain"]["nonces"]
    first, second = satellite_nonces
    assert first != second
    assert protocol.NONCE.fullmatch(first) and protocol.NONCE.fullmatch(second)


def test_the_update_messages_are_frozen():
    # Changing any of this breaks every satellite in the house: an old satellite can only
    # be updated by a newer brain if both still mean the same by these messages.
    assert protocol.FROZEN_UPDATE_MESSAGES == {
        "hello": {"fields": (), "optional": ("version", "updates", "update_format"), "payload": False},
        "update_offer": {"fields": ("id", "version", "format", "size", "chunks", "proof", "retry"),
                         "optional": (), "payload": False},
        "update_chunk": {"fields": ("id", "index"), "optional": (), "payload": True},
        "update_end": {"fields": ("id",), "optional": (), "payload": False},
        "update_installing": {"fields": ("version",), "optional": (), "payload": False},
        "update_result": {"fields": ("version", "ok"), "optional": ("error", "needs_you"), "payload": False},
    }
    assert protocol.COMMIT.fullmatch("0123456789abcdef" * 2 + "01234567")
    assert protocol.UPDATE_FORMATS == ("zip", "bundle")
    assert protocol.UPDATE_CHUNK == 256 * 1024 <= protocol.MAX_AUDIO
    assert protocol.UPDATE_MOST == 64 * 1024 * 1024
    assert protocol.MOST_UPDATE_ERROR == 300


ARCHIVE = bytes(range(256)) * 8
COMMIT_ID = "0123456789abcdef" * 2 + "01234567"


def _update(archive=ARCHIVE, password="secret", first="a" * 32, second="b" * 32, version=COMMIT_ID, format="zip"):
    return protocol.update_proof(password, first, second, version, format, archive)


def test_an_update_proof_checks_with_the_same_everything():
    assert _update() == _update()
    assert len(_update()) == 64


def test_a_tampered_archive_doesnt_prove():
    middle = len(ARCHIVE) // 2
    changed = []
    for index in (0, middle, len(ARCHIVE) - 1):
        data = bytearray(ARCHIVE)
        data[index] ^= 1
        changed.append(bytes(data))
    changed += [ARCHIVE + b"x", ARCHIVE[:-1]]
    for archive in changed:
        assert _update(archive) != _update()


def test_another_commit_doesnt_prove():
    assert _update(version="f" * 40) != _update()


def test_another_format_doesnt_prove():
    assert _update(format="bundle") != _update()


def test_a_proof_from_another_connection_doesnt_prove():
    outcome, _ = _handshake("pw", {"bedroom": "pw"})
    first, second = outcome["brain"]["nonces"]
    other, _ = _handshake("pw", {"bedroom": "pw"})
    third, fourth = other["brain"]["nonces"]
    here = _update(password="pw", first=first, second=second)
    assert _update(password="pw", first=third, second=fourth) != here
    assert _update(password="pw", first=second, second=first) != here


def test_an_update_proof_is_never_a_handshake_proof():
    update = _update(archive=b"")
    assert update != protocol.proof("secret", "brain", "a" * 32, "b" * 32)
    assert update != protocol.proof("secret", "satellite", "a" * 32, "b" * 32)


def test_another_password_doesnt_prove():
    assert _update(password="other") != _update()


# The phone's app speaks this from Kotlin, so what it and the brain say to each other is written down
# once, and each side is held to it: the brain here, and the phone in android's ProtocolTest.kt.
EXAMPLES = json.loads((Path(__file__).parent / "fixtures" / "protocol_examples.json").read_text(encoding="utf-8"))
FROM_BRAIN, FROM_PHONE = ([one for one in EXAMPLES["messages"] if one["from"] == side] for side in ("brain", "phone"))


def _bytes(one):
    """An example as it goes over the connection: its line, and its audio if it has any."""
    return one["line"].encode() + b"\n" + bytes.fromhex(one["payload_hex"])


def _example(kind):
    """The first example of a message."""
    return next(one for one in EXAMPLES["messages"] if one["type"] == kind)


def _example_from(side, kind):
    """The first example of a message which both sides send, as this one sends it."""
    return next(one for one in EXAMPLES["messages"] if (one["from"], one["type"]) == (side, kind))


def _phone(stream):
    """The brain's view of a phone which has connected."""
    pytest.importorskip("numpy")
    from voice_assistant.remote import RemoteSatellite
    return RemoteSatellite(stream, {"name": "phone", "hostname": "phone", "sample_rate": 48000, "unclean": False,
                                    "push_to_talk": True, "machine": "phone", "conversations": True})


def test_every_example_is_the_brains_or_the_phones():
    assert FROM_BRAIN and FROM_PHONE and len(FROM_BRAIN) + len(FROM_PHONE) == len(EXAMPLES["messages"])


@pytest.mark.parametrize("one", FROM_BRAIN, ids=lambda one: one["type"])
def test_what_the_brain_sends_a_phone_is_the_example_byte_for_byte(one):
    stream = io.BytesIO()
    protocol.send(stream, one["type"], bytes.fromhex(one["payload_hex"]), **one["fields"])
    assert stream.getvalue() == _bytes(one)


@pytest.mark.parametrize("one", FROM_PHONE, ids=lambda one: one["type"])
def test_what_a_phone_sends_is_read_as_the_example_says(one):
    message, payload = protocol.receive(io.BytesIO(_bytes(one)))
    assert payload == bytes.fromhex(one["payload_hex"])
    assert message == {"type": one["type"], **one["fields"], **({"bytes": len(payload)} if payload else {})}


def test_the_examples_are_what_the_brains_own_code_sends(monkeypatch):
    # Not only what protocol.send makes of them: a field renamed where it is sent would pass that,
    # and leave the phone reading one which never comes.
    np = pytest.importorskip("numpy")
    from voice_assistant import remote
    stream = io.BytesIO()
    phone = _phone(stream)
    monkeypatch.setattr(remote, "_listen_ids", itertools.count(4))
    monkeypatch.setattr(remote, "_playback_ids", itertools.count(12))
    monkeypatch.setattr(remote, "_journey_ids", itertools.count(1))
    monkeypatch.setattr(remote, "_player_ids", itertools.count(1))
    monkeypatch.setattr(remote, "_call_ids", itertools.count(1))
    monkeypatch.setattr(remote, "wall_clock", lambda: _example("call")["fields"]["until"] - protocol.CALL_COUNTS)
    phone._handle({"type": "ping"}, b"")
    phone._handle({"type": "wake", **_example("wake")["fields"]}, b"")
    phone.stop_listening(phone.wakes.get_nowait()["feed"])
    phone.listen()
    phone.listen(open=True)
    phone.set_conversation(True)
    phone.speaker.play_file("/sounds/listening.wav", volume=0.6)
    phone.speaker.play_file("/sounds/timer_beep.b.wav", volume=0.8, kind="announcement", start=1.5, length=3.0)
    reply = phone.speaker.play_stream([np.array([0, 0.5, -0.5, -1], np.float32)], 22050, 0.6)
    for thread in threading.enumerate():
        if thread.name == "remote-feed":
            thread.join(5)
    reply.paused = True
    reply.volume = 0.3
    reply.fade_to(0.15, 0.25)
    reply.stop()
    phone.speaker.play_file("/sounds/alarm_sound.wav", kind="announcement", length=8.0, ring=True)
    phone.speaker.play_stream([], 22050, 0.8, kind="announcement", ring=False)
    for thread in threading.enumerate():
        if thread.name == "remote-feed":
            thread.join(5)
    phone.speaker.stop(["reply", "announcement"])
    phone.speaker.stop()
    phone.speaker.silence("announcement")
    phone.speaker.allow("announcement")
    for one in FROM_BRAIN:
        if one["type"] == "state":
            phone.set_state(**one["fields"])
    phone.send_wake_file("hey_nova.onnx", 0, bytes.fromhex(_example_from("brain", "wake_file")["payload_hex"]))
    phone.send_wake_file("hey_nova.onnx", 0, None)
    phone.send_alarms(**_example("alarms")["fields"])
    phone.settle_away()
    phone.send_phrase(bytes.fromhex(_example("phrase")["payload_hex"]), **_example("phrase")["fields"])
    phone.send("quiet", on=True)
    phone.ask_where(wait=0)
    phone.ask_where(name=True, wait=0)
    phone.open_journey("waze", "Work", "driving", (55.25, 3.5), wait=0)
    phone.open_journey("maps", "the station", "transit", wait=0)
    phone.open_journey("waze", "the station", "driving", metres=10300, wait=0)
    phone.ask_player(wait=0)
    phone.ask_player(wanted=True, wait=0)
    phone.tell_player("pause", wait=0)
    phone.tell_player("seek", to=61250, wait=0)
    song, other, paused = (one["fields"]["song"] for one in FROM_BRAIN if one["type"] == "player_play")
    phone.play_playlist("From Nova", song, at=61250, age=300, wait=0)
    phone.play_playlist("From Nova", other, wait=0)
    phone.play_playlist("From Nova", paused, at=61250, still=True, wait=0)
    phone.call("01914980123", "Example Sports Centre", wait=0)
    phone.call("07700900123", wait=0)
    # What it sends of a drive as one goes on is held to these in tests/test_brain.py.
    for one in FROM_BRAIN:
        if one["type"].startswith("drive"):
            phone.send(one["type"], **one["fields"])

    sent = stream.getvalue()
    wanted = [_bytes(one) for one in FROM_BRAIN if one["type"] not in ("challenge", "ready", "refused")]
    assert [one for one in wanted if one not in sent] == []
    assert len(sent) == sum(len(one) for one in wanted)


def test_the_brain_understands_everything_a_phone_says(caplog):
    phone = _phone(io.BytesIO())
    for one in FROM_PHONE:
        if one["type"] not in ("hello", "proof"):
            phone._handle({"type": one["type"], **one["fields"]}, bytes.fromhex(one["payload_hex"]))
    # A message it doesn't know, or one which makes no sense to it, is a warning at least.
    assert [record.message for record in caplog.records if record.levelno >= logging.WARNING] == []


def test_the_examples_handshake_lets_the_phone_in(monkeypatch, caplog):
    monkeypatch.setattr(protocol.secrets, "token_hex", lambda size: _example("challenge")["fields"]["nonce"])
    said = io.BytesIO()
    stream = io.BufferedRWPair(io.BytesIO(_bytes(_example("hello")) + _bytes(_example("proof"))), said)
    admitted = protocol.admit(stream, {"phone": EXAMPLES["proofs"][0]["password"]}.get)

    assert said.getvalue() == _bytes(_example("challenge")) + _bytes(_example("ready"))
    assert (admitted["machine"], admitted["push_to_talk"], admitted["conversations"]) == ("phone", True, True)
    assert (admitted["hostname"], admitted["app"]) == ("Beyoncé's phone", 1)
    assert [record.message for record in caplog.records if record.levelno >= logging.WARNING] == []


def test_the_examples_hello_of_a_drive_is_a_phone_which_listens_and_of_a_walk_one_which_is_tapped():
    # What _admitted says for itself.
    its_own = ("name", "hostname", "nonce", "sample_rate", "unclean")
    car, walk = (one["fields"] for one in FROM_PHONE if one["type"] == "hello" and "drive" in one["fields"])
    said = {name: value for name, value in car.items() if name not in its_own}
    admitted = _admitted(**said)
    assert (admitted["drive"], admitted["push_to_talk"], admitted["wake_word"]) == ("car", False, "Hey Nova")
    said = {name: value for name, value in walk.items() if name not in its_own}
    admitted = _admitted(**said)
    assert (admitted["drive"], admitted["push_to_talk"], admitted["wake_word"]) == ("walk", True, None)


def test_a_piece_of_a_wake_word_file_fits_in_one_message():
    assert protocol.WAKE_PIECE == 256 * 1024 < protocol.MAX_AUDIO


def test_the_examples_proofs_are_the_ones_the_brain_makes():
    for one in EXAMPLES["proofs"]:
        assert protocol.proof(one["password"], one["role"], one["first"], one["second"]) == one["proof"]


# Where a phone says it is. The made-up places are in the middle of the North Sea.
SEA = {"latitude": 55.5, "longitude": 3.25, "accuracy": 12.5, "age": 1.5}


def test_where_a_phone_is_is_read_with_nothing_but_what_it_holds():
    assert protocol.parse_here({"type": "here", "id": "where-1", "speed": 31, **SEA}) == SEA
    assert protocol.parse_here({**SEA, "latitude": -90, "longitude": 180}) == {**SEA, "latitude": -90.0, "longitude": 180.0}
    assert protocol.parse_here({**SEA, "place": "Example Road, Sometown"})["place"] == "Example Road, Sometown"
    # Not knowing how sure it is keeps nobody from their answer, nor does a place which can't be one.
    assert protocol.parse_here({**SEA, "accuracy": None, "place": "two\nlines"}) == {**SEA, "accuracy": None}
    assert protocol.parse_here({**SEA, "place": "Example Road, Sometown", "town": "Sometown"})["town"] == "Sometown"
    assert "town" not in protocol.parse_here({**SEA, "town": 5})
    assert "place" not in protocol.parse_here({**SEA, "place": "x" * (protocol.MOST_PLACE + 1)})


@pytest.mark.parametrize("problem", protocol.WHERE_PROBLEMS)
def test_why_a_phone_cant_say_where_it_is_is_read_even_with_a_place(problem):
    assert protocol.parse_here({**SEA, "problem": problem}) == {"problem": problem}


@pytest.mark.parametrize("wrong", [
    {"latitude": 91}, {"latitude": True}, {"latitude": "55.5"}, {"latitude": None}, {"latitude": float("nan")},
    {"longitude": -180.5}, {"longitude": float("inf")}, {"age": -1}, {"age": None}, {"problem": "lost"}, {"problem": 5}])
def test_a_place_which_makes_no_sense_is_none(wrong):
    assert protocol.parse_here({**SEA, **wrong}) == {"problem": "none"}


# The music on a phone, with a song nobody has made.
PLAYER = {"access": True, "app": "app.symfonik.music.player", "symfonium": True, "title": "Example Song",
          "artist": "The Examples", "album": "Made Up", "duration": 240000, "position": 61250, "playing": True}


def test_the_music_on_a_phone_is_read_with_nothing_but_what_it_holds():
    assert protocol.parse_player({"type": "player", "id": "player-1", "more": 1, **PLAYER}) == {**PLAYER, "hushed": False}
    assert protocol.parse_player({**PLAYER, "hushed": True})["hushed"] is True
    # Without the access, or a player, there is nothing else to say, whatever comes with it.
    assert protocol.parse_player({**PLAYER, "access": False}) == {"access": False}
    assert protocol.parse_player({}) == {"access": False}
    assert protocol.parse_player({"access": True}) == {"access": True, "app": None}
    assert protocol.parse_player({**PLAYER, "app": 5}) == {"access": True, "app": None}


@pytest.mark.parametrize("said, taken", [
    ({"title": None}, {"title": None}), ({"title": 5}, {"title": None}), ({"title": " \n "}, {"title": None}),
    ({"title": "two\nlines"}, {"title": "two lines"}), ({"artist": "x" * 500}, {"artist": "x" * 200}),
    # A family in one emoji is held together by characters which can't be seen.
    ({"album": "\U0001F468\u200D\U0001F469"}, {"album": "\U0001F468\u200D\U0001F469"}),
    ({"duration": None}, {"duration": None}), ({"duration": 0}, {"duration": None}), ({"duration": True}, {"duration": None}),
    ({"position": -5}, {"position": 0}), ({"position": float("nan")}, {"position": 0}), ({"position": "5"}, {"position": 0}),
    ({"playing": False, "paused_for": 90000.5}, {"playing": False, "paused_for": 90000}), ({"paused_for": 90000}, {}),
    ({"playing": False, "paused_for": -1}, {"playing": False}), ({"playing": False, "paused_for": "5"}, {"playing": False}),
    ({"playing": "yes"}, {"playing": False}), ({"symfonium": 1}, {"symfonium": False})])
def test_what_makes_no_sense_of_a_phones_music_is_not_known(said, taken):
    assert protocol.parse_player({**PLAYER, **said}) == {**PLAYER, "hushed": False, **taken}
