"""
Remote Satellite Test
Checks the brain's side of one satellite - playing, stopping and hearing through it -
against a fake satellite over a socketpair, which reads what the brain sends with the
real protocol. Needs numpy installed (as it is on the Pi), and is skipped anywhere it isn't.
"""

import io
import itertools
import json
import logging
import select
import socket
import struct
import threading
import time

import pytest

np = pytest.importorskip("numpy")

from voice_assistant import protocol, recording, remote, satellite_link
from voice_assistant.config import LIMITS
from voice_assistant.remote import RemoteSatellite

HELLO = {"name": "bedroom", "hostname": "pi", "sample_rate": 48000, "unclean": False}


def wait_for(condition, seconds=5):
    # Counted in loops, not read from a clock, as a test may patch the brain's clock.
    for _ in range(int(seconds / 0.005)):
        if condition():
            return True
        time.sleep(0.005)
    return False


def ends_at_once(feed):
    """Whether reading on from the end of a feed returns straight away, as it does once the feed has ended."""
    started = time.monotonic()
    feed.listen().read(100)
    return time.monotonic() - started < 1.0


class FakeSatellite:
    """The Pi's end of the connection: keeps everything the brain sends, and says what it's told to."""

    def __init__(self, sock):
        self.socket = sock
        self.stream = sock.makefile("rwb")
        self.received = []
        self.lock = threading.Lock()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            while True:
                self.received.append(protocol.receive(self.stream))
        except (OSError, protocol.ProtocolError):
            pass

    def say(self, kind, payload=b"", **fields):
        with self.lock:
            protocol.send(self.stream, kind, payload, **fields)

    def messages(self, kind):
        return [message for message, _ in self.received if message["type"] == kind]

    def payloads(self, kind):
        return [payload for message, payload in self.received if message["type"] == kind]

    def go(self):
        try:
            self.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.socket.close()


def connect(stream_class=satellite_link.Stream, **said):
    """
    The brain's view of a satellite which has just been admitted, serving on a thread of
    its own - with anything else its hello said, e.g. media_controls=True.
    """
    ours, theirs = socket.socketpair()
    # Short, so the brain's reading wakes often to check on the satellite.
    ours.settimeout(0.05)
    satellite = RemoteSatellite(stream_class(ours), dict(HELLO, **said))
    fake = FakeSatellite(theirs)
    serving = threading.Thread(target=satellite.serve, daemon=True)
    serving.start()
    return satellite, fake, serving


def disconnect(satellite, fake, serving):
    satellite.close()
    fake.go()
    serving.join(2)


@pytest.fixture
def pair():
    made = connect()
    yield made
    disconnect(*made)


class Pieces:
    """A stream's pieces, which notes being closed - as a generator making speech would be."""

    def __init__(self, pieces):
        self.pieces = iter(pieces)
        self.closed = threading.Event()

    def __iter__(self):
        return self

    def __next__(self):
        return next(self.pieces)

    def close(self):
        self.closed.set()


class Failing(Pieces):
    """A stream's pieces which fail once the ones given are used up, as speech can part way through a reply."""

    def __next__(self):
        try:
            return super().__next__()
        except StopIteration:
            raise RuntimeError("the voice failed") from None


class Chunky(satellite_link.Stream):
    """
    A stream which writes in small pieces, as it does a big message on a busy connection,
    giving another thread the chance to write in between.
    """

    def write(self, data):
        for begin in range(0, len(data), 100):
            super().write(data[begin:begin + 100])
            time.sleep(0)


class Breakable:
    """A stream which takes what's written until it's broken, then fails as a hung-up connection does."""

    def __init__(self):
        self.broken = False

    def write(self, data):
        if self.broken:
            raise BrokenPipeError("hung up")

    def flush(self):
        pass


def test_the_satellite_is_known_by_its_hello(pair):
    satellite, fake, serving = pair
    assert (satellite.name, satellite.hostname, satellite.sample_rate) == ("bedroom", "pi", 48000)
    assert satellite.speaker.sample_rate == 48000
    assert satellite.connected


def test_a_stream_reaches_the_satellite_as_16_bit_pieces(pair):
    satellite, fake, serving = pair
    speech = np.linspace(-1, 1, 5000, dtype=np.float32)
    playback = satellite.speaker.play_stream(iter([speech[:3000], speech[3000:]]), sample_rate=22050, volume=0.5)

    assert wait_for(lambda: fake.messages("stream_end"))
    assert fake.messages("play_stream") == [{"type": "play_stream", "id": playback.id, "rate": 22050, "channels": 1,
                                             "volume": 0.5, "kind": "reply", "paused": False}]
    kinds = [message["type"] for message, _ in fake.received]
    assert kinds[0] == "play_stream" and kinds[-1] == "stream_end"
    assert set(kinds[1:-1]) == {"stream_audio"}
    assert all(message["id"] == playback.id for message, _ in fake.received)
    # Each piece is at most 100ms of it.
    pieces = fake.payloads("stream_audio")
    assert all(len(piece) <= 2205 * 2 for piece in pieces)
    sent = np.concatenate([np.frombuffer(piece, "<i2") for piece in pieces])
    assert len(sent) == 5000
    assert np.abs(sent / 32768 - speech).max() < 1 / 16384
    assert playback.duration == pytest.approx(5000 / 22050)


def test_music_goes_in_stereo_and_keeps_close_to_what_has_played(pair):
    satellite, fake, serving = pair
    song = np.tile(np.array([[0.25, -0.25]], dtype=np.float32), (500, 1))
    playback = satellite.speaker.play_stream((song for _ in range(10)), sample_rate=1000, kind="music",
                                             most_ahead=1.0)

    # A second of it, and the piece which went past that, then nothing more until
    # the satellite has played some.
    assert wait_for(lambda: len(fake.messages("stream_audio")) == 11)
    time.sleep(0.2)
    assert len(fake.messages("stream_audio")) == 11
    assert fake.messages("play_stream")[0]["channels"] == 2
    first = np.frombuffer(fake.payloads("stream_audio")[0], "<i2").reshape(-1, 2)
    assert len(first) == 100
    assert (first[:, 0] == 8192).all() and (first[:, 1] == -8192).all()

    # A second played, at the satellite's own rate.
    fake.say("progress", id=playback.id, position=48000)
    assert wait_for(lambda: len(fake.messages("stream_audio")) == 21)
    time.sleep(0.2)
    assert len(fake.messages("stream_audio")) == 21
    assert playback.position == 48000


def test_waiting_ends_when_the_satellite_says_played(pair):
    satellite, fake, serving = pair
    playback = satellite.speaker.play_file("/home/nova/sounds/timer.wav", volume=0.4, kind="announcement",
                                           start=2.0, length=3.0)

    assert wait_for(lambda: fake.messages("play_sound"))
    assert fake.messages("play_sound") == [{"type": "play_sound", "id": playback.id, "name": "timer.wav",
                                            "volume": 0.4, "kind": "announcement", "start": 2.0, "length": 3.0}]
    assert playback.wait(0.1) is False
    assert not playback.done

    fake.say("played", id=playback.id, stopped=False, position=144000)
    assert playback.wait(2) is True
    assert playback.done
    assert playback.position == 144000


def test_a_wake_brings_a_feed_of_the_recording(pair):
    satellite, fake, serving = pair
    heard = (np.arange(4800) % 1000).astype(np.int16)

    fake.say("wake", talked_over=True)
    for piece in np.split(heard, 3):
        fake.say("audio", piece.tobytes())
    fake.say("audio_end", reason="limit")

    wake = satellite.wakes.get(timeout=2)
    assert wake["talked_over"] is True
    assert np.array_equal(wake["feed"].listen(start=0).read(4800), heard)
    assert ends_at_once(wake["feed"])


def test_a_recording_the_satellite_ended_on_a_press_says_so(pair):
    satellite, fake, serving = pair
    feed = satellite.listen()
    fake.say("audio_end", reason="pressed")
    assert wait_for(lambda: feed.ended) and feed.pressed

    # Not at its limit, nor when the brain stops it.
    feed = satellite.listen()
    fake.say("audio_end", reason="limit")
    assert wait_for(lambda: feed.ended) and not feed.pressed
    feed = satellite.listen()
    satellite.stop_listening(feed)
    assert feed.ended and not feed.pressed


def test_a_recording_the_satellite_ended_at_its_limit_says_so(pair):
    # With the user still talking, as the brain would have stopped it otherwise - which it tells them.
    satellite, fake, serving = pair
    feed = satellite.listen()
    fake.say("audio_end", reason="limit")
    assert wait_for(lambda: feed.ended) and feed.limit

    # Not on a press, nor when the brain stops it.
    feed = satellite.listen()
    fake.say("audio_end", reason="pressed")
    assert wait_for(lambda: feed.ended) and not feed.limit
    feed = satellite.listen()
    satellite.stop_listening(feed)
    assert feed.ended and not feed.limit


def test_a_wake_says_how_much_of_its_recording_is_from_before_it(pair):
    # In samples - or nothing, from a satellite which doesn't say, when the session
    # goes by its own setting.
    satellite, fake, serving = pair
    fake.say("wake", talked_over=False, pre_roll=4800)
    fake.say("wake", talked_over=False)
    fake.say("wake", talked_over=False, pre_roll=-1)
    fake.say("wake", talked_over=False, pre_roll=True)
    assert [satellite.wakes.get(timeout=2)["pre_roll"] for _ in range(4)] == [4800, None, None, None]


def test_a_wake_which_cant_be_heard_says_why(pair):
    # A press on a Mac which macOS isn't letting use the microphone: all a press does, and no audio.
    satellite, fake, serving = pair
    fake.say("wake", talked_over=False, pressed=True, pre_roll=0, unheard="mic_refused")
    fake.say("wake", talked_over=False, pressed=True, pre_roll=0)
    fake.say("wake", talked_over=False, pressed=True, pre_roll=0, unheard=["Say this instead"])
    unheard, ordinary, odd = (satellite.wakes.get(timeout=2) for _ in range(3))
    assert unheard["unheard"] == "mic_refused" and unheard["pressed"] is True
    # Only ever a kind, and only when it's said.
    assert "unheard" not in ordinary and "unheard" not in odd


def test_a_pressed_wake_is_marked(pair):
    # A push-to-talk satellite says a recording started on a press, not on a wake word,
    # and has no pre-roll to send. An ordinary wake says nothing of it.
    satellite, fake, serving = pair
    fake.say("wake", talked_over=False, pressed=True, pre_roll=0)
    fake.say("wake", talked_over=False, pre_roll=4800)
    fake.say("wake", talked_over=False, pressed=False)
    fake.say("wake", talked_over=False, pressed="yes")
    pressed, ordinary, unpressed, odd = (satellite.wakes.get(timeout=2) for _ in range(4))
    assert pressed["pressed"] is True
    assert pressed["pre_roll"] == 0
    for wake in (ordinary, unpressed, odd):
        assert "pressed" not in wake


def test_the_satellite_says_it_is_push_to_talk():
    ours, theirs = socket.socketpair()
    try:
        assert RemoteSatellite(satellite_link.Stream(ours), dict(HELLO, push_to_talk=True)).push_to_talk is True
        assert RemoteSatellite(satellite_link.Stream(ours), dict(HELLO)).push_to_talk is False
    finally:
        ours.close()
        theirs.close()


def test_hello_fields_kept():
    ours, theirs = socket.socketpair()
    try:
        said = RemoteSatellite(satellite_link.Stream(ours), dict(HELLO, machine="pc", saves_notes=True))
        assert said.machine == "pc" and said.saves_notes is True
        silent = RemoteSatellite(satellite_link.Stream(ours), dict(HELLO))
        assert silent.machine is None and silent.saves_notes is False
    finally:
        ours.close()
        theirs.close()


def test_the_satellite_says_it_has_media_controls():
    ours, theirs = socket.socketpair()
    try:
        assert RemoteSatellite(satellite_link.Stream(ours), dict(HELLO, media_controls=True)).media_controls is True
        assert RemoteSatellite(satellite_link.Stream(ours), dict(HELLO)).media_controls is False
    finally:
        ours.close()
        theirs.close()


@pytest.fixture
def answer_notes():
    """
    Gives a test a way to have a fake satellite answer each save_note it's sent, with the same id and
    the answer given. The answering ends with the test - left to poll for ever, each would wake 200
    times a second through every test which follows.
    """
    over = threading.Event()
    threads = []

    def answer(fake, **answer):
        def answering():
            seen = 0
            while not over.is_set():
                if len(fake.messages("save_note")) > seen:
                    seen += 1
                    try:
                        fake.say("note_saved", id=fake.messages("save_note")[seen - 1]["id"], **answer)
                    except OSError:
                        return
                over.wait(0.005)

        threads.append(threading.Thread(target=answering, daemon=True, name="answering"))
        threads[-1].start()

    yield answer
    over.set()
    for thread in threads:
        thread.join(2)
    assert not any(thread.is_alive() for thread in threads)


def test_save_note_sends_and_returns_the_answer(pair, answer_notes):
    satellite, fake, serving = pair
    answer_notes(fake, file="Bins.txt")

    assert satellite.save_note("Bins", "green on Tuesday") == {"file": "Bins.txt"}

    (message,), (text,) = fake.messages("save_note"), fake.payloads("save_note")
    assert message["title"] == "Bins" and isinstance(message["id"], str)
    # The text goes as the message's payload, as a line of JSON is only 4096 bytes long.
    assert text.decode() == "green on Tuesday"
    assert "text" not in message


def test_save_note_returns_the_satellites_reason(pair, answer_notes):
    satellite, fake, serving = pair
    answer_notes(fake, error="There's no Downloads folder to save it in.")

    assert satellite.save_note("Bins", "x") == {"error": "There's no Downloads folder to save it in."}


def test_the_longest_note_and_a_hostile_title_still_make_a_message_the_satellite_can_read(pair, answer_notes):
    # A note's text is up to 50,000 characters - 200,000 bytes of UTF-8 at worst - and
    # a title may be anything, but a line of JSON may not be over protocol.MAX_LINE. An
    # emoji is the worst, as it's 12 bytes there.
    satellite, fake, serving = pair
    answer_notes(fake, file="x.txt")
    text = "\u00e9\u4e2d" * 25_000

    assert satellite.save_note("\U0001F600" * 500, text) == {"file": "x.txt"}

    (message,), (payload,) = fake.messages("save_note"), fake.payloads("save_note")
    # Compared first: pytest would otherwise work out how 50,000 characters differ, which can run for hours.
    same = payload.decode() == text
    assert same
    assert len(message["title"]) <= remote.MOST_TITLE_SENT


def test_a_note_with_a_character_which_cant_be_encoded_still_reaches_the_satellite_to_refuse(pair, answer_notes):
    # A lone surrogate from a broken reply: it's the satellite, with notes.save_note,
    # which says it can't be written, as it says it for anything else.
    satellite, fake, serving = pair
    answer_notes(fake, error="The file couldn't be written.")

    assert satellite.save_note("Bins", "a\ud800b") == {"error": "The file couldn't be written."}
    assert fake.payloads("save_note")[0].decode("utf-8", "surrogatepass") == "a\ud800b"


def test_save_note_gives_up_after_the_wait(pair, caplog):
    satellite, fake, serving = pair
    started = time.monotonic()

    assert satellite.save_note("Bins", "x", wait=0.2) is None
    assert 0.2 <= time.monotonic() - started < 2
    # An answer which comes too late is ignored, and neither an error nor kept.
    id = fake.messages("save_note")[0]["id"]
    with caplog.at_level(logging.WARNING):
        fake.say("note_saved", id=id, file="Bins.txt")
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
    assert caplog.records == []
    assert satellite._note_waits == {}


def test_notes_are_told_apart_by_their_ids(pair):
    satellite, fake, serving = pair
    results = {}

    def ask(title):
        results[title] = satellite.save_note(title, "x", wait=5)

    threads = [threading.Thread(target=ask, args=(title,)) for title in ("one", "two")]
    for thread in threads:
        thread.start()
    assert wait_for(lambda: len(fake.messages("save_note")) == 2)
    # Answered the other way round to how they were asked.
    for message in reversed(fake.messages("save_note")):
        fake.say("note_saved", id=message["id"], file=f"{message['title']}.txt")
    for thread in threads:
        thread.join(5)
    assert results == {"one": {"file": "one.txt"}, "two": {"file": "two.txt"}}


def test_an_answer_for_another_note_doesnt_end_the_wait(pair):
    satellite, fake, serving = pair
    results = []
    thread = threading.Thread(target=lambda: results.append(satellite.save_note("Bins", "x", wait=0.3)))
    thread.start()
    assert wait_for(lambda: fake.messages("save_note"))
    fake.say("note_saved", id="note-nobody-asked-for", file="Other.txt")
    thread.join(5)
    assert results == [None]


def test_an_answer_which_says_nothing_is_ignored(pair, caplog):
    satellite, fake, serving = pair
    results = []
    thread = threading.Thread(target=lambda: results.append(satellite.save_note("Bins", "x", wait=0.3)))
    thread.start()
    assert wait_for(lambda: fake.messages("save_note"))
    with caplog.at_level(logging.WARNING):
        fake.say("note_saved", id=fake.messages("save_note")[0]["id"], file=5)
        thread.join(5)
    assert results == [None]
    assert "without saying" in caplog.text


def test_save_note_ends_when_the_satellite_goes(pair):
    satellite, fake, serving = pair
    results = []
    started = time.monotonic()
    thread = threading.Thread(target=lambda: results.append(satellite.save_note("Bins", "x", wait=30)))
    thread.start()
    assert wait_for(lambda: fake.messages("save_note"))

    fake.go()
    thread.join(5)

    assert results == [None]
    assert time.monotonic() - started < 5
    assert satellite._note_waits == {}


def test_a_note_for_a_satellite_which_has_gone_isnt_waited_for(pair):
    satellite, fake, serving = pair
    satellite.close()
    started = time.monotonic()

    assert satellite.save_note("Bins", "x", wait=30) is None
    assert time.monotonic() - started < 2
    assert fake.messages("save_note") == []


def test_the_buttons_of_windows_media_controls_are_passed_on():
    satellite, fake, serving = made = connect(media_controls=True)
    try:
        for action in ("play", "pause", "next", "previous"):
            fake.say("media", action=action)
        assert [satellite.media_presses.get(timeout=2) for _ in range(4)] == ["play", "pause", "next", "previous"]
    finally:
        disconnect(*made)


def test_a_media_button_which_isnt_one_of_the_four_is_dropped(caplog):
    satellite, fake, serving = made = connect(media_controls=True)
    try:
        with caplog.at_level(logging.WARNING):
            for action in ("stop", "PLAY", 3, None, ["pause"]):
                fake.say("media", action=action)
            fake.say("media")
            fake.say("media", action="next")
            assert satellite.media_presses.get(timeout=2) == "next"
        assert satellite.media_presses.empty()
        assert len([record for record in caplog.records if "media" in record.getMessage()]) == 6
        # The connection is kept.
        assert satellite.connected
    finally:
        disconnect(*made)


def test_media_buttons_from_a_satellite_which_didnt_say_it_has_them_are_dropped(pair):
    satellite, fake, serving = pair
    fake.say("media", action="pause")
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert satellite.media_presses.empty()


def test_what_plays_reaches_the_satellite_with_its_cover_only_when_given(pair):
    satellite, fake, serving = pair
    assert satellite.send_now_playing("playing", "Song", "Band", "Album", cover=b"jpeg")
    assert satellite.send_now_playing("paused", "Song", "Band", "Album")
    assert satellite.send_now_playing("paused", "Song", "Band", "Album", cover=None)
    assert satellite.send_now_playing("stopped", "", "", "")
    assert wait_for(lambda: len(fake.messages("now_playing")) == 4)
    assert [message for message, _ in fake.received if message["type"] == "now_playing"] == [
        {"type": "now_playing", "state": "playing", "track": "Song", "artist": "Band", "album": "Album",
         "cover": True, "bytes": 4},
        {"type": "now_playing", "state": "paused", "track": "Song", "artist": "Band", "album": "Album"},
        {"type": "now_playing", "state": "paused", "track": "Song", "artist": "Band", "album": "Album",
         "cover": False},
        {"type": "now_playing", "state": "stopped", "track": "", "artist": "", "album": ""}]
    assert fake.payloads("now_playing") == [b"jpeg", b"", b"", b""]


def test_long_names_in_any_script_are_cut_to_fit_one_line(pair):
    # A character outside the Basic Multilingual Plane is 12 bytes of JSON, as a pair of
    # \u escapes - so 500 of each, uncut, would be far past the line the satellite reads,
    # and it would drop the connection.
    satellite, fake, serving = pair
    note = "\U0001F3B5"
    assert satellite.send_now_playing("playing", note * 500, note * 500, note * 500, cover=b"jpeg")
    assert wait_for(lambda: fake.messages("now_playing"))
    [message] = fake.messages("now_playing")
    assert message["track"] == message["artist"] == message["album"] == note * remote.MOST_TEXT
    assert len(json.dumps(message).encode()) + 1 <= protocol.MAX_LINE
    assert fake.payloads("now_playing") == [b"jpeg"]
    # And the connection carries on.
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert satellite.connected


def test_a_follow_up_is_heard_until_the_brain_stops_listening(pair):
    satellite, fake, serving = pair
    answer = np.arange(1600, dtype=np.int16)

    feed = satellite.listen()
    assert wait_for(lambda: fake.messages("listen"))
    fake.say("audio", answer.tobytes())
    assert np.array_equal(feed.listen(start=0).read(1600), answer)

    satellite.stop_listening(feed)
    assert wait_for(lambda: fake.messages("stop_listening"))
    # Already on its way as the brain stopped listening, so it goes nowhere.
    fake.say("audio", answer.tobytes())
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert feed.position == 1600
    assert ends_at_once(feed)


@pytest.fixture
def talker():
    """A satellite which said it knows conversations."""
    made = connect(conversations=True)
    yield made
    disconnect(*made)


def test_an_open_listen_is_asked_for_open_and_its_feed_has_no_limit(talker):
    satellite, fake, serving = talker
    assert satellite.can_converse
    feed = satellite.listen(open=True)
    assert wait_for(lambda: fake.messages("listen"))
    (listen,) = fake.messages("listen")
    assert listen["open"] is True and listen["recording"].startswith("listen-")

    # More than the 40 seconds an ordinary feed keeps, and then some, in the biggest messages there are.
    piece = np.full(protocol.MAX_AUDIO // 2, 7, dtype=np.int16)
    for _ in range(9):
        fake.say("audio", piece.tobytes())
    assert wait_for(lambda: feed.position == 9 * len(piece))
    assert 9 * len(piece) > recording.MAX_FEED_SECONDS * 16000
    assert not feed.ended and feed.open
    # What it holds doesn't go on growing with it - see AudioFeed.
    assert len(feed._samples) <= 2 * recording.OPEN_KEEP_SECONDS * 16000

    satellite.stop_listening(feed)
    assert wait_for(lambda: fake.messages("stop_listening"))
    assert fake.messages("stop_listening") == [{"type": "stop_listening", "recording": listen["recording"]}]


def test_an_ordinary_listen_is_still_asked_for_as_it_always_was(talker):
    satellite, fake, serving = talker
    feed = satellite.listen()
    assert wait_for(lambda: fake.messages("listen"))
    assert "open" not in fake.messages("listen")[0] and not feed.open
    piece = np.full(protocol.MAX_AUDIO // 2, 7, dtype=np.int16)
    for _ in range(5):
        fake.say("audio", piece.tobytes())
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    # Dropped past its cap, as it always was.
    assert feed.position == round(recording.MAX_FEED_SECONDS * 16000)


def test_a_wakes_feed_has_no_limit_only_in_a_conversation_there(talker):
    satellite, fake, serving = talker
    piece = np.full(protocol.MAX_AUDIO // 2, 7, dtype=np.int16)
    wakes = itertools.count(1)

    def wake_and_send():
        made = next(wakes)
        fake.say("wake", talked_over=True, recording=f"wake-{made}")
        wake = satellite.wakes.get(timeout=2)
        for _ in range(9):
            fake.say("audio", piece.tobytes())
        # Everything sent before it has been taken once it is answered.
        fake.say("ping")
        assert wait_for(lambda: len(fake.messages("pong")) == made)
        return wake["feed"]

    # Capped as it always was, outside a conversation.
    feed = wake_and_send()
    assert not feed.open and feed.position == round(recording.MAX_FEED_SECONDS * 16000)

    # In one there, a turn the wake word or a press begins - over a reply, say - is as long as the satellite,
    # told it is on, lets it be, up to the longest turn which can be set. It isn't open, which keeps only the
    # last of what it's fed: its start is still there however long it waits to be read, through a long think.
    assert satellite.set_conversation(True) is True
    feed = wake_and_send()
    assert not feed.open and not feed.ended and feed.position == 9 * len(piece)
    assert 9 * len(piece) > 2 * recording.OPEN_KEEP_SECONDS * 16000
    assert (feed.listen(start=0).read(len(piece)) == 7).all()
    longest = LIMITS[("conversation", "longest_turn")].high
    assert recording.MAX_TURN_FEED_SECONDS * 16000 >= longest * 16000 + protocol.MAX_AUDIO // 2

    # And capped again once it has ended.
    assert satellite.set_conversation(False) is True
    feed = wake_and_send()
    assert not feed.open and feed.position == round(recording.MAX_FEED_SECONDS * 16000)


def test_a_satellite_which_doesnt_know_conversations_is_never_sent_them(pair):
    satellite, fake, serving = pair
    assert not satellite.can_converse
    feed = satellite.listen(open=True)
    assert wait_for(lambda: fake.messages("listen"))
    # An ordinary listen, in the feed and as it is asked for.
    assert fake.messages("listen")[0].keys() == {"type", "recording"} and not feed.open
    assert satellite.set_conversation(True) is False
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert fake.messages("conversation") == []
    assert satellite.connected


def test_the_brain_tells_a_satellite_a_conversation_has_started_and_ended(talker):
    satellite, fake, serving = talker
    assert satellite.set_conversation(True) is True
    assert satellite.set_conversation(False) is True
    assert wait_for(lambda: len(fake.messages("conversation")) == 2)
    assert fake.messages("conversation") == [{"type": "conversation", "on": True},
                                             {"type": "conversation", "on": False}]
    fake.go()
    assert wait_for(lambda: not satellite.connected)
    assert satellite.set_conversation(True) is False


def test_cut_in_sets_the_feeds_event(talker):
    satellite, fake, serving = talker
    feed = satellite.listen(open=True)
    assert wait_for(lambda: fake.messages("listen"))
    recording = fake.messages("listen")[0]["recording"]
    assert not feed.cut_in.is_set()
    # One for a recording which has been replaced isn't this one's.
    fake.say("cut_in", recording="listen-0")
    fake.say("ping")
    assert wait_for(lambda: len(fake.messages("pong")) == 1)
    assert not feed.cut_in.is_set()

    fake.say("cut_in", recording=recording)
    assert feed.cut_in.wait(2)


def test_a_cut_in_which_names_no_recording_is_for_the_one_being_sent(talker):
    satellite, fake, serving = talker
    feed = satellite.listen(open=True)
    fake.say("cut_in")
    assert feed.cut_in.wait(2)


def test_a_cut_in_with_nothing_listening_is_ignored(talker):
    satellite, fake, serving = talker
    fake.say("cut_in", recording="listen-1")
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert satellite.connected


def test_echo_ready_is_false_until_said(talker):
    satellite, fake, serving = talker
    assert satellite.echo_ready is False
    fake.say("echo_ready", ready=True)
    assert wait_for(lambda: satellite.echo_ready is True)
    fake.say("echo_ready", ready=False)
    assert wait_for(lambda: satellite.echo_ready is False)


def test_a_microphone_which_doesnt_hear_its_speaker_is_only_one_which_says_so(talker):
    satellite, fake, serving = talker
    assert satellite.echo_unheard is False
    # A satellite from before this says only whether it's ready.
    fake.say("echo_ready", ready=True)
    assert wait_for(lambda: satellite.echo_ready is True)
    assert satellite.echo_unheard is False
    fake.say("echo_ready", ready=True, unheard=True)
    assert wait_for(lambda: satellite.echo_unheard is True)
    # The speaker heard after all, its sound being taken out.
    fake.say("echo_ready", ready=True)
    assert wait_for(lambda: satellite.echo_unheard is False)
    # Never without being ready, and only true itself.
    fake.say("echo_ready", ready=False, unheard=True)
    fake.say("echo_ready", ready=True, unheard="yes")
    assert wait_for(lambda: satellite.echo_ready is True)
    assert satellite.echo_unheard is False


def _answered(fake):
    """Waits until the satellite's messages so far have been read."""
    before = len(fake.messages("pong"))
    fake.say("ping")
    assert wait_for(lambda: len(fake.messages("pong")) > before)


def test_what_a_satellite_last_found_of_its_speaker_is_kept_once_its_conversation_ends(talker):
    # A computer measures only in a conversation, and what plays there afterwards is still in
    # its user's ears - see Session.playing_here.
    satellite, fake, serving = talker
    changes = []
    satellite.on_speaker_unheard = lambda: changes.append(satellite.speaker_unheard)
    # Nothing found yet, and "not ready" outside a conversation says nothing either way.
    assert satellite.speaker_unheard is None
    fake.say("echo_ready", ready=False)
    _answered(fake)
    assert satellite.speaker_unheard is None

    satellite.conversing = True
    fake.say("echo_ready", ready=True, unheard=True)
    assert wait_for(lambda: satellite.speaker_unheard is True)
    # The conversation over, its canceller is let go: what it found stands.
    satellite.conversing = False
    fake.say("echo_ready", ready=False)
    _answered(fake)
    assert satellite.speaker_unheard is True

    # In the next, the speaker is heard after all.
    satellite.conversing = True
    fake.say("echo_ready", ready=True)
    assert wait_for(lambda: satellite.speaker_unheard is False)
    satellite.conversing = False
    fake.say("echo_ready", ready=False)
    _answered(fake)
    assert satellite.speaker_unheard is False
    # The brain is told only as it changes.
    assert changes == [True, False]


def test_headphones_taken_back_part_way_through_a_conversation_are_no_longer_known(talker):
    # Remembered from the last conversation, and then the first sound played is heard: until
    # the canceller has lined up on it, it is neither.
    satellite, fake, serving = talker
    changes = []
    satellite.on_speaker_unheard = lambda: changes.append(satellite.speaker_unheard)
    satellite.conversing = True
    fake.say("echo_ready", ready=True, unheard=True)
    assert wait_for(lambda: satellite.speaker_unheard is True)
    fake.say("echo_ready", ready=False)
    assert wait_for(lambda: satellite.speaker_unheard is None)
    assert changes == [True, None]


def test_a_change_in_what_was_found_which_cant_be_passed_on_doesnt_stop_the_satellite_being_read(talker, caplog):
    satellite, fake, serving = talker
    satellite.on_speaker_unheard = lambda: 1 / 0
    satellite.conversing = True
    fake.say("echo_ready", ready=True, unheard=True)
    assert wait_for(lambda: satellite.speaker_unheard is True)
    _answered(fake)
    assert satellite.connected


def test_what_a_satellite_says_of_its_echo_canceller_is_logged_as_it_changes(talker, caplog):
    # On 28 November nothing said what the brain had been told, as a computer's headphones came and went.
    satellite, fake, serving = talker
    with caplog.at_level(logging.INFO, logger="voice_assistant.remote"):
        fake.say("echo_ready", ready=False)
        fake.say("echo_ready", ready=True, unheard=True)
        fake.say("echo_ready", ready=True, unheard=True)
        fake.say("echo_ready", ready=True)
        fake.say("echo_ready", ready=False)
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
    said = [record.getMessage() for record in caplog.records if "own sound" in record.getMessage()]
    assert said == [f"The {satellite.name} satellite's microphone doesn't hear its speaker, so none of Nova's own "
                    f"sound is in what it hears",
                    f"The {satellite.name} satellite is taking Nova's own sound out of what it hears",
                    f"The {satellite.name} satellite isn't taking Nova's own sound out of what it hears"]


def test_an_echo_ready_which_isnt_true_or_false_is_left_alone(talker, caplog):
    satellite, fake, serving = talker
    fake.say("echo_ready", ready=True)
    assert wait_for(lambda: satellite.echo_ready is True)
    with caplog.at_level(logging.WARNING):
        fake.say("echo_ready", ready="yes")
        fake.say("echo_ready")
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
    assert satellite.echo_ready is True and caplog.text.count("echo_ready without true or false") == 2


def test_a_follow_up_is_numbered_and_stopping_it_says_which(pair):
    satellite, fake, serving = pair
    feed = satellite.listen()
    assert wait_for(lambda: fake.messages("listen"))
    (listen,) = fake.messages("listen")
    # Never a number the satellite gives a wake's recording, "wake-1" on, so a stop for
    # one can't be taken for the other.
    assert listen["recording"].startswith("listen-")

    satellite.stop_listening(feed)
    assert wait_for(lambda: fake.messages("stop_listening"))
    assert fake.messages("stop_listening") == [{"type": "stop_listening", "recording": listen["recording"]}]
    satellite.listen()
    assert wait_for(lambda: len(fake.messages("listen")) == 2)
    assert fake.messages("listen")[1]["recording"] != listen["recording"]


def test_stopping_a_wake_says_which_recording_the_satellite_said_it_was(pair):
    satellite, fake, serving = pair
    fake.say("wake", talked_over=False, recording="wake-7")
    feed = satellite.wakes.get(timeout=2)["feed"]

    satellite.stop_listening(feed)
    assert wait_for(lambda: fake.messages("stop_listening"))
    assert fake.messages("stop_listening") == [{"type": "stop_listening", "recording": "wake-7"}]
    assert ends_at_once(feed)


@pytest.mark.parametrize("said", [{}, {"recording": 7}, {"recording": ["wake-7"]}])
def test_a_satellite_which_doesnt_number_its_recordings_is_stopped_as_it_always_was(pair, said):
    # Today's Pi says no number with its wake, so is sent nothing it hasn't been before.
    satellite, fake, serving = pair
    fake.say("wake", talked_over=False, **said)
    feed = satellite.wakes.get(timeout=2)["feed"]

    satellite.stop_listening(feed)
    assert wait_for(lambda: fake.messages("stop_listening"))
    assert fake.messages("stop_listening") == [{"type": "stop_listening"}]


@pytest.mark.parametrize("numbered", [True, False])
def test_stopping_a_recording_the_satellite_ended_itself_leaves_its_next_one_going(pair, numbered):
    # The first ran to its limit, and the wake word was said again before the brain
    # stopped listening to it - so stopping it then ended the second, on both sides.
    satellite, fake, serving = pair
    first = {"recording": "wake-1"} if numbered else {}
    second = {"recording": "wake-2"} if numbered else {}
    fake.say("wake", talked_over=False, **first)
    fake.say("audio", np.ones(1600, np.int16).tobytes())
    fake.say("audio_end", reason="limit")
    fake.say("wake", talked_over=False, **second)
    earlier = satellite.wakes.get(timeout=2)["feed"]
    later = satellite.wakes.get(timeout=2)["feed"]

    satellite.stop_listening(earlier)
    fake.say("audio", np.ones(1600, np.int16).tobytes())
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert later.position == 1600
    # Nothing to stop: the satellite ended it, and a stop now could only end the next.
    assert fake.messages("stop_listening") == []

    satellite.stop_listening(later)
    assert wait_for(lambda: fake.messages("stop_listening"))
    assert fake.messages("stop_listening") == [{"type": "stop_listening", **second}]
    assert ends_at_once(later)


def test_the_brain_sends_the_fade(pair):
    satellite, fake, serving = pair
    song = np.zeros((100, 2), dtype=np.float32)
    playback = satellite.speaker.play_stream(iter([song]), kind="reply")
    assert wait_for(lambda: fake.messages("play_stream"))

    playback.fade_to(0.3, 0.05)

    assert wait_for(lambda: fake.messages("set_playback"))
    assert fake.messages("set_playback") == [{"type": "set_playback", "id": playback.id, "volume": 0.3,
                                              "fade": 0.05}]
    # The brain's own record is where it is going.
    assert playback.volume == 0.3


def test_pausing_music_tells_the_satellite(pair):
    satellite, fake, serving = pair
    song = np.zeros((100, 2), dtype=np.float32)
    playback = satellite.speaker.play_stream(iter([song]), kind="music", paused=True)
    assert wait_for(lambda: fake.messages("play_stream"))
    assert fake.messages("play_stream")[0]["paused"] is True

    playback.paused = False
    playback.volume = 0.3
    playback.paused = True

    assert wait_for(lambda: len(fake.messages("set_playback")) == 3)
    assert fake.messages("set_playback") == [{"type": "set_playback", "id": playback.id, "paused": False},
                                             {"type": "set_playback", "id": playback.id, "volume": 0.3},
                                             {"type": "set_playback", "id": playback.id, "paused": True}]
    assert playback.paused is True
    assert playback.volume == 0.3


def test_a_late_played_from_an_old_connection_finishes_nothing_on_the_new_one():
    # The satellite reports a sound's end on whichever link it has by then, so an id which
    # the new connection reused would end the new connection's sound.
    old_connection = connect()
    old = old_connection[0].speaker.play_file("chime.wav")
    disconnect(*old_connection)

    satellite, fake, serving = connect()
    try:
        new = satellite.speaker.play_file("chime.wav")
        assert new.id != old.id

        fake.say("played", id=old.id, stopped=False, position=100)
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
        assert not new.done

        fake.say("played", id=new.id, stopped=False, position=200)
        assert new.wait(2)
    finally:
        disconnect(satellite, fake, serving)


def test_stopping_one_sound_stops_only_that_one(pair):
    satellite, fake, serving = pair
    beep = satellite.speaker.play_file("volume_beep.wav", volume=0.5)
    reply = satellite.speaker.play_file("reply.wav")

    beep.stop()
    assert beep.done and not reply.done
    # Already stopped, so there's nothing more to say.
    beep.stop()

    assert wait_for(lambda: fake.messages("stop"))
    time.sleep(0.05)
    assert fake.messages("stop") == [{"type": "stop", "id": beep.id}]


def test_stopping_tells_the_satellite_what_to_stop(pair):
    satellite, fake, serving = pair
    speaker = satellite.speaker
    reply = speaker.play_file("reply.wav")
    alarm = speaker.play_file("alarm.wav", kind="announcement")

    speaker.stop(["reply"])
    assert reply.done and not alarm.done
    speaker.silence("announcement")
    assert alarm.done
    speaker.allow("announcement")
    speaker.stop()

    assert wait_for(lambda: len(fake.received) == 6)
    assert [message for message, _ in fake.received[2:]] == [{"type": "stop", "kinds": ["reply"]},
                                                              {"type": "silence", "kind": "announcement"},
                                                              {"type": "allow", "kind": "announcement"},
                                                              {"type": "stop", "kinds": None}]


STOPPING = pytest.mark.parametrize("stopping", [
    lambda speaker: speaker.stop(),
    lambda speaker: speaker.stop(["reply"]),
    lambda speaker: speaker.silence("reply"),
], ids=["everything", "a kind", "silence"])


@STOPPING
def test_a_sound_started_while_a_stop_is_sent_isnt_finished_by_it(stopping):
    # Another thread's reply starts after the satellite was told to stop, so it plays
    # there - and mustn't be taken as stopped here, where it would be waited on no more.
    started = []

    def send(kind, payload=b"", /, **fields):
        if kind in ("stop", "silence") and not started:
            started.append(speaker.play_file("late.wav"))
        return True

    speaker = remote.RemoteSpeaker(send, 48000)
    earlier = speaker.play_file("earlier.wav")

    stopping(speaker)

    assert earlier.done
    assert not started[0].done


@STOPPING
def test_a_sound_whose_play_is_still_being_sent_isnt_finished_by_a_stop_which_gets_there_first(stopping):
    # Another thread's reply is kept by its id, and its play message is queued behind a
    # stop from a thread which wins the satellite's lock first: the stop reaches the
    # satellite before the play, so the sound plays there - or, after a silence, is refused
    # there and reported finished - and mustn't be taken here as stopped.
    wire = []
    started = []

    def send(kind, payload=b"", /, **fields):
        if kind == "play_sound" and not started:
            started.append(True)
            # The stop gets in between the sound being kept and its message being sent.
            stopping(speaker)
        wire.append(kind)
        return True

    speaker = remote.RemoteSpeaker(send, 48000)

    late = speaker.play_file("late.wav")

    assert wire in (["stop", "play_sound"], ["silence", "play_sound"])
    assert not late.done


def test_state_alarms_the_phrase_and_restarts_reach_the_satellite(pair):
    satellite, fake, serving = pair
    volumes = {"general": 0.5, "alarm": 1.0, "music": 0.3}
    entries = [{"id": "kitchen@1700000000", "due": 1700000000.0, "kind": "timer", "sound": "timer.wav"}]
    phrase = np.arange(100, dtype=np.int16).tobytes()

    satellite.set_state(volumes, True)
    satellite.send_alarms(entries)
    satellite.send_phrase(phrase, 22050)
    satellite.restart()

    assert wait_for(lambda: len(fake.received) == 4)
    assert fake.received == [({"type": "state", "volumes": volumes, "muted": True}, b""),
                             ({"type": "alarms", "entries": entries}, b""),
                             ({"type": "phrase", "rate": 22050, "bytes": 200}, phrase),
                             ({"type": "restart"}, b"")]


def test_a_copy_too_long_for_one_line_sends_the_soonest_rings_which_fit(pair, caplog):
    # Sixty rings in a week - nine alarms every day, say - with long ids and times, as a
    # reminder's are. Sent whole, the line was past what the satellite reads, so it
    # dropped the connection and was sent the same copy again as soon as it was back.
    satellite, fake, serving = pair
    entries = [{"id": f"timer-{100 + n}@{1796454000 + n * 600}", "due": 1796454000.123456 + n * 600,
                "kind": "timer", "sound": "reminder_sound.wav"} for n in range(60)]

    with caplog.at_level(logging.INFO, logger="voice_assistant.remote"):
        assert satellite.send_alarms(entries)

    assert wait_for(lambda: fake.messages("alarms"))
    [message] = fake.messages("alarms")
    sent = len(message["entries"])
    assert 0 < sent < 60
    # The soonest, in order.
    assert message["entries"][0] == entries[0]
    assert message["entries"][-1] == entries[sent - 1]
    assert f"{60 - sent} of its" in caplog.text
    # And the connection carries on.
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert satellite.connected


def test_the_longest_request_goes_with_the_state_only_when_given(pair):
    satellite, fake, serving = pair
    volumes = {"general": 0.5, "alarm": 1.0, "music": 0.3}

    satellite.set_state(volumes, False)
    satellite.set_state(volumes, False, 20.0)

    assert wait_for(lambda: len(fake.received) == 2)
    assert fake.received == [({"type": "state", "volumes": volumes, "muted": False}, b""),
                             ({"type": "state", "volumes": volumes, "muted": False, "longest_request": 20.0}, b"")]


def test_the_wake_confidence_goes_with_the_state_only_when_given(pair):
    # Just another field, so an older satellite's state is as it was, and one which doesn't know it ignores it.
    satellite, fake, serving = pair
    volumes = {"general": 0.5, "alarm": 1.0, "music": 0.3}

    satellite.set_state(volumes, False, 20.0)
    satellite.set_state(volumes, False, 20.0, wake_confidence=0.75)
    satellite.set_state(volumes, True, wake_confidence=0.5)

    assert wait_for(lambda: len(fake.received) == 3)
    assert fake.received == [
        ({"type": "state", "volumes": volumes, "muted": False, "longest_request": 20.0}, b""),
        ({"type": "state", "volumes": volumes, "muted": False, "longest_request": 20.0, "wake_confidence": 0.75}, b""),
        ({"type": "state", "volumes": volumes, "muted": True, "wake_confidence": 0.5}, b"")]


def test_the_usual_wake_confidence_goes_with_the_state_only_when_given(pair):
    # Beside the one in force, so the satellite can log a wake the raised one dropped.
    satellite, fake, serving = pair
    volumes = {"general": 0.5, "alarm": 1.0, "music": 0.3}

    satellite.set_state(volumes, False, wake_confidence=0.75)
    satellite.set_state(volumes, False, wake_confidence=0.75, usual_wake_confidence=0.5)

    assert wait_for(lambda: len(fake.received) == 2)
    assert fake.received == [
        ({"type": "state", "volumes": volumes, "muted": False, "wake_confidence": 0.75}, b""),
        ({"type": "state", "volumes": volumes, "muted": False, "wake_confidence": 0.75,
          "usual_wake_confidence": 0.5}, b"")]


def test_the_voice_check_goes_with_the_state_only_when_given(pair):
    # Just another field, as the wake confidence is, so an older satellite ignores it.
    satellite, fake, serving = pair
    volumes = {"general": 0.5, "alarm": 1.0, "music": 0.3}

    satellite.set_state(volumes, False, 20.0, wake_confidence=0.75)
    satellite.set_state(volumes, False, 20.0, wake_confidence=0.75, voice_check=0.2)
    satellite.set_state(volumes, True, voice_check=0)

    assert wait_for(lambda: len(fake.received) == 3)
    assert fake.received == [
        ({"type": "state", "volumes": volumes, "muted": False, "longest_request": 20.0, "wake_confidence": 0.75}, b""),
        ({"type": "state", "volumes": volumes, "muted": False, "longest_request": 20.0, "wake_confidence": 0.75,
          "voice_check": 0.2}, b""),
        ({"type": "state", "volumes": volumes, "muted": True, "voice_check": 0}, b"")]


def test_the_screen_orb_goes_with_the_state_only_when_given(pair):
    # Just another field, so a satellite which doesn't show one - or an older one - is sent its state as it was.
    satellite, fake, serving = pair
    volumes = {"general": 0.5, "alarm": 1.0, "music": 0.3}
    orb = {"on": True, "place": "top left", "size": "small"}

    satellite.set_state(volumes, False)
    satellite.set_state(volumes, False, screen_orb=orb)

    assert wait_for(lambda: len(fake.received) == 2)
    assert fake.received == [({"type": "state", "volumes": volumes, "muted": False}, b""),
                             ({"type": "state", "volumes": volumes, "muted": False, "screen_orb": orb}, b"")]


def test_app_goes_in_the_state_message_only_when_given(pair):
    # Just another field, so a satellite which has no app - or an older one - is sent its state as it was.
    satellite, fake, serving = pair
    volumes = {"general": 0.5, "alarm": 1.0, "music": 0.3}
    app = {"shortcut": "ctrl+alt+n", "page": "", "mic_mute_minutes": 60}

    satellite.set_state(volumes, False)
    satellite.set_state(volumes, False, app=app)

    assert wait_for(lambda: len(fake.received) == 2)
    assert fake.received == [({"type": "state", "volumes": volumes, "muted": False}, b""),
                             ({"type": "state", "volumes": volumes, "muted": False, "app": app}, b"")]


def test_shortcut_taken_is_passed_to_the_session(pair, caplog):
    # The satellite keeps it, one for each connection, and the session says what its satellite does.
    satellite, fake, serving = pair
    assert satellite.shortcut_taken is False
    with caplog.at_level(logging.WARNING):
        fake.say("shortcut_taken", taken=True)
        assert wait_for(lambda: satellite.shortcut_taken)
        # Not a yes or no, so it's not believed, and the last one stands.
        fake.say("shortcut_taken", taken="yes")
        fake.say("shortcut_taken")
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
        assert satellite.shortcut_taken is True
        assert len([record for record in caplog.records if "shortcut" in record.getMessage()]) == 2
        fake.say("shortcut_taken", taken=False)
        assert wait_for(lambda: not satellite.shortcut_taken)
    assert satellite.connected


def test_a_satellite_says_what_is_wrong_with_its_microphone_and_when_nothing_is(pair, caplog):
    # Nothing wrong until it says, one for each connection, for the settings page's row.
    satellite, fake, serving = pair
    assert satellite.mic_problem is None
    with caplog.at_level(logging.WARNING):
        fake.say("microphone", problem="mic_refused")
        assert wait_for(lambda: satellite.mic_problem == "mic_refused")
        # One the brain doesn't know, and one which doesn't say, change nothing.
        fake.say("microphone", problem="mic_on_fire")
        fake.say("microphone", problem=True)
        fake.say("microphone")
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
        assert satellite.mic_problem == "mic_refused"
        assert len([record for record in caplog.records if "microphone problem" in record.getMessage()]) == 3
        fake.say("microphone", problem=None)
        assert wait_for(lambda: satellite.mic_problem is None)
        # And a recording given up because the microphone gave nothing.
        fake.say("microphone", problem="mic_silent")
        assert wait_for(lambda: satellite.mic_problem == "mic_silent")
    assert satellite.connected


def test_what_a_satellite_asks_nova_to_say_is_passed_to_its_session_by_kind(pair, caplog):
    satellite, fake, serving = pair
    asked = []
    # Before its session is there to say it, it's let go.
    fake.say("say", what="mic_refused")
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    satellite.on_say = asked.append
    with caplog.at_level(logging.WARNING):
        fake.say("say", what="mic_refused")
        assert wait_for(lambda: asked == ["mic_refused"])
        # Only ever a kind: words of its own, or none, are dropped.
        fake.say("say", what=["Say this instead"])
        fake.say("say")
        fake.say("ping")
        assert wait_for(lambda: len(fake.messages("pong")) == 2)
    assert asked == ["mic_refused"]
    assert len([record for record in caplog.records if "say without saying what" in record.getMessage()]) == 2
    assert satellite.connected


def test_at_home_sets_away(pair, caplog):
    # At home until the satellite says otherwise, one for each connection.
    satellite, fake, serving = pair
    assert satellite.away is False
    with caplog.at_level(logging.INFO):
        fake.say("at_home", home=False)
        assert wait_for(lambda: satellite.away)
        # Said again as it was, nothing changes and nothing more is logged.
        fake.say("at_home", home=False)
        fake.say("at_home", home=True)
        assert wait_for(lambda: not satellite.away)
    assert len([record for record in caplog.records if "home" in record.getMessage()]) == 2
    assert satellite.connected


def test_a_phone_says_when_another_app_plays_and_since_when_is_kept(caplog):
    satellite, fake, serving = connect(machine="phone")
    try:
        assert satellite.others_play_since is None
        before = time.monotonic()
        fake.say("playing", on=True)
        assert wait_for(lambda: satellite.others_play_since is not None)
        since = satellite.others_play_since
        assert before <= since <= time.monotonic()
        # Said again, or as something which isn't true or false, it is still since then.
        fake.say("playing", on=True)
        fake.say("playing", on="no")
        assert wait_for(lambda: "sent playing" in caplog.text)
        assert satellite.others_play_since == since
        fake.say("playing", on=False)
        assert wait_for(lambda: satellite.others_play_since is None)
    finally:
        disconnect(satellite, fake, serving)


def test_only_a_phone_says_that_another_app_plays(pair, caplog):
    satellite, fake, serving = pair
    fake.say("playing", on=True)
    assert wait_for(lambda: "sent playing" in caplog.text)
    assert satellite.others_play_since is None


def test_that_a_satellite_said_it_is_home_is_told_from_one_which_never_says(pair):
    satellite, fake, serving = pair
    assert satellite.away is False and satellite.said_home is False
    for home in (True, False, True):
        fake.say("at_home", home=home)
        assert wait_for(lambda: satellite.said_home is home) and satellite.away is not home


def test_at_home_that_isnt_a_bool_is_ignored(pair, caplog):
    satellite, fake, serving = pair
    fake.say("at_home", home=False)
    assert wait_for(lambda: satellite.away)
    with caplog.at_level(logging.WARNING):
        for said in ({"home": "yes"}, {"home": 1}, {}):
            fake.say("at_home", **said)
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
    assert satellite.away is True
    assert len([record for record in caplog.records if "at_home" in record.getMessage()]) == 3
    assert satellite.connected


def test_messages_sent_from_several_threads_arrive_whole_and_in_order():
    # Music, speech and the session's own messages are all sent from threads of their own.
    satellite, fake, serving = connect(Chunky)
    sent = []

    def send_many(number):
        for n in range(20):
            sent.append(satellite.send("stream_audio", bytes([number]) * 1500, id=str(number), n=n))

    try:
        threads = [threading.Thread(target=send_many, args=(number,)) for number in range(1, 5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5)

        assert len(sent) == 80 and all(sent)
        assert wait_for(lambda: len(fake.received) == 80)
        for number in range(1, 5):
            mine = [(message, payload) for message, payload in fake.received if message["id"] == str(number)]
            assert [message["n"] for message, _ in mine] == list(range(20))
            assert all(payload == bytes([number]) * 1500 for _, payload in mine)
    finally:
        disconnect(satellite, fake, serving)


def test_a_send_which_fails_ends_what_was_playing_and_whatever_is_started_after():
    stream = Breakable()
    satellite = RemoteSatellite(stream, dict(HELLO))
    speaker = satellite.speaker
    # Endless, and held back by most_ahead, so only the satellite going can end it.
    song = Pieces(np.zeros((100, 2), dtype=np.float32) for _ in iter(int, 1))
    music = speaker.play_stream(song, sample_rate=1000, kind="music", most_ahead=0.5)
    chime = speaker.play_file("chime.wav")
    assert satellite.connected and not music.done and not chime.done

    stream.broken = True
    later = speaker.play_file("later.wav")

    # The failed send is the brain finding the satellite gone: nothing waits on it any more.
    assert not satellite.connected
    assert later.done and chime.done and music.wait(2)
    assert song.closed.wait(2)
    assert satellite.send("restart") is False


def test_a_stream_whose_pieces_fail_part_way_still_ends_where_it_got_to(pair, caplog):
    satellite, fake, serving = pair
    pieces = Failing([np.zeros(2205, dtype=np.float32)])

    with caplog.at_level(logging.ERROR, logger=remote.__name__):
        playback = satellite.speaker.play_stream(pieces, sample_rate=22050)
        assert wait_for(lambda: fake.messages("stream_end"))

    assert [message["type"] for message, _ in fake.received] == ["play_stream", "stream_audio", "stream_end"]
    assert [(record.levelno, record.getMessage()) for record in caplog.records] == [
        (logging.ERROR, "A streamed reply sound failed part way: the voice failed")]
    assert pieces.closed.is_set()
    # Not lost with it: the satellite plays what it has, and says so.
    assert satellite.connected and not playback.done
    fake.say("played", id=playback.id, stopped=False, position=2205)
    assert playback.wait(2)


def test_audio_too_long_for_the_satellite_isnt_sent(pair):
    satellite, fake, serving = pair
    # The satellite would drop the connection over it.
    assert satellite.send_phrase(b"\x00" * (protocol.MAX_AUDIO + 2), 22050) is False
    satellite.restart()
    assert wait_for(lambda: fake.received)
    assert [message["type"] for message, _ in fake.received] == ["restart"]
    assert satellite.connected


def test_what_rang_while_away_is_passed_on(pair):
    satellite, fake, serving = pair
    fake.say("away", rang=["kitchen@1700000000", "wake-up@1700003600"], dismissed=["wake-up@1700003600"],
             ringing=["kitchen@1700000000"])
    # Or without what's still ringing, from a satellite which doesn't say.
    fake.say("away", rang=["kitchen@1700000000"], dismissed=[])
    assert satellite.away_reports.get(timeout=2) == {"rang": ["kitchen@1700000000", "wake-up@1700003600"],
                                                     "dismissed": ["wake-up@1700003600"],
                                                     "ringing": ["kitchen@1700000000"], "snoozed": {}}
    assert satellite.away_reports.get(timeout=2) == {"rang": ["kitchen@1700000000"], "dismissed": [], "ringing": [],
                                                     "snoozed": {}}


@pytest.mark.parametrize("said, taken", [
    ({"timer-1@1700000000": 1700000600.5, "alarm-2@1700000000": 1700000600},
     {"timer-1@1700000000": 1700000600.5, "alarm-2@1700000000": 1700000600}),
    # What makes no sense is left out, and the rest is taken.
    ({"timer-1@1": "soon", "timer-2@1": None, "timer-3@1": True, "timer-4@1": float("nan"), "timer-5@1": 1e300,
      "timer-6@1": -1, "timer-7@1": 1700000600}, {"timer-7@1": 1700000600}),
    (["timer-1@1"], {}), ("timer-1@1", {}), (None, {})])
def test_what_was_snoozed_there_is_passed_on(pair, said, taken):
    satellite, fake, serving = pair
    fake.say("away", rang=[], dismissed=[], ringing=[], snoozed=said)
    assert satellite.away_reports.get(timeout=2)["snoozed"] == taken
    assert satellite.connected


def test_pings_are_answered(pair):
    satellite, fake, serving = pair
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))


def closed(ours, theirs):
    theirs.close()


def reset(ours, theirs):
    # Closing with no time to linger resets the connection rather than closing it.
    theirs.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    theirs.close()
    # The reset has arrived once there's something to read.
    assert select.select([ours], [], [], 5)[0]


@pytest.mark.parametrize("hang_up, family", [(closed, socket.AF_UNIX), (reset, socket.AF_INET)],
                         ids=["broken pipe", "reset"])
def test_a_send_which_finds_the_satellite_already_gone_says_so_plainly(hang_up, family, caplog):
    # As after the brain was paused: the satellite gave up on it and hung up, leaving
    # pings for the brain to answer once it carried on - with a pipe broken, or reset.
    caplog.set_level(logging.INFO, logger=remote.__name__)
    if family == socket.AF_UNIX:
        ours, theirs = socket.socketpair()
    else:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            theirs = socket.create_connection(listener.getsockname(), timeout=5)
            ours, _ = listener.accept()
    ours.settimeout(5)
    satellite = RemoteSatellite(satellite_link.Stream(ours), dict(HELLO))
    hang_up(ours, theirs)
    try:
        assert satellite.send("pong") is False
    finally:
        ours.close()
    assert not satellite.connected
    assert [(record.levelno, record.getMessage()) for record in caplog.records] == [
        (logging.INFO, "The bedroom satellite had already hung up, so 'pong' wasn't sent")]


def test_a_send_which_fails_otherwise_is_a_warning(caplog):
    class Stalled:
        def write(self, data):
            raise TimeoutError("timed out")

        def flush(self):
            pass

    satellite = RemoteSatellite(Stalled(), dict(HELLO))
    assert satellite.send("restart") is False
    assert not satellite.connected
    assert [(record.levelno, record.getMessage()) for record in caplog.records] == [
        (logging.WARNING, "Couldn't send 'restart' to the bedroom satellite (timed out)")]


def test_when_the_satellite_goes_every_playback_and_feed_ends(pair):
    satellite, fake, serving = pair
    speaker = satellite.speaker
    # Endless, and held back by most_ahead, so only the satellite going can end it.
    song = Pieces(np.zeros((100, 2), dtype=np.float32) for _ in iter(int, 1))
    music = speaker.play_stream(song, sample_rate=1000, kind="music", most_ahead=0.5)
    chime = speaker.play_file("chime.wav")
    fake.say("wake", talked_over=False)
    feed = satellite.wakes.get(timeout=2)["feed"]
    assert wait_for(lambda: fake.messages("play_sound"))

    fake.go()

    serving.join(2)
    assert not serving.is_alive()
    assert not satellite.connected
    assert music.done and chime.done
    assert music.wait(0) and chime.wait(0)
    assert song.closed.wait(2)
    assert ends_at_once(feed)


def test_nothing_heard_for_15_seconds_counts_as_the_satellite_gone(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(remote, "monotonic", lambda: now[0])
    satellite, fake, serving = connect()
    try:
        now[0] += 14.0
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
        # Fourteen seconds on from the ping, which was the last heard.
        now[0] += 14.0
        time.sleep(0.2)
        assert satellite.connected
        now[0] += 1.5
        serving.join(2)
        assert not serving.is_alive()
        assert not satellite.connected
    finally:
        disconnect(satellite, fake, serving)


def test_closing_lets_the_satellite_go(pair):
    satellite, fake, serving = pair
    satellite.close()
    serving.join(2)
    assert not serving.is_alive()
    assert not satellite.connected


def test_nothing_plays_on_a_satellite_which_isnt_connected(pair):
    satellite, fake, serving = pair
    speaker = satellite.speaker
    satellite.close()
    serving.join(2)

    speech = Pieces([np.zeros(100, dtype=np.float32)])
    played = [speaker.play(np.zeros(100, dtype=np.float32)), speaker.play_stream(speech),
              speaker.play_file("chime.wav")]
    # Already finished, as Speaker's are with no speaker to play on, so whatever
    # waits on one doesn't need to check for None first.
    assert all(playback.done and playback.wait(0) and playback.duration == 0 for playback in played)
    # Closed, so whatever was making it stops.
    assert speech.closed.is_set()
    for playback in played:
        playback.paused = True
        playback.stop()
    assert satellite.send("restart") is False
    assert ends_at_once(satellite.listen())
    time.sleep(0.1)
    assert fake.received == []


def test_the_speaker_says_when_it_starts_and_stops_speaking():
    sent = []
    speaker = remote.RemoteSpeaker(lambda *args, **fields: sent.append((args, fields)) or True, 48000)
    heard = []
    speaker.on_speech = heard.append

    reply = speaker.play_stream(iter([]), kind="reply")
    assert heard == [True] and speaker.speaking
    # A second while the first goes on changes nothing; music and the satellite's own sounds never count.
    speaker.play_stream(iter([]), kind="announcement")
    speaker.play_stream(iter([]), kind="music")
    speaker.play_file("listening.wav")
    assert heard == [True]
    speaker._played(reply.id, None)
    assert heard == [True]
    for playback in list(speaker._playing.values()):
        speaker._played(playback.id, None)
    assert heard == [True, False]


def test_the_speaker_stops_speaking_when_the_satellite_goes():
    speaker = remote.RemoteSpeaker(lambda *args, **fields: True, 48000)
    heard = []
    speaker.on_speech = heard.append
    speaker.play_stream(iter([]), kind="reply")
    speaker._gone()
    assert heard == [True, False]


def test_speech_the_satellite_couldnt_be_sent_never_counts():
    speaker = remote.RemoteSpeaker(lambda *args, **fields: False, 48000)
    heard = []
    speaker.on_speech = heard.append
    speaker.play_stream(iter([]), kind="reply")
    assert heard == []
    assert not speaker.speaking


def test_a_sound_cut_off_by_the_satellite_going_is_lost_and_one_which_ended_or_was_stopped_is_not():
    connected = [True]
    speaker = remote.RemoteSpeaker(lambda *args, **fields: connected[0], 48000)
    ended, stopped, cut_off = (speaker.play_stream(iter([]), kind="music") for _ in range(3))
    speaker._played(ended.id, 1000)
    stopped.stop()
    speaker._gone()
    # Nor can one be sent once it has gone.
    connected[0] = False
    never_sent = speaker.play_stream(iter([]), kind="music")

    assert [ended.lost, stopped.lost, cut_off.lost, never_sent.lost] == [False, False, True, True]
    assert all(playback.done for playback in (ended, stopped, cut_off, never_sent))


def say_json(fake, kind, value):
    fake.say(kind, json.dumps(value).encode())


def test_apps_passed_on_validated(caplog):
    made = connect(opens=True)
    satellite, fake, serving = made
    try:
        got = []
        satellite.on_apps = lambda name, apps: got.append((name, apps))
        good = {"id": "firefox", "name": "Firefox", "kind": "app"}
        with caplog.at_level(logging.WARNING):
            say_json(fake, "apps", [good, {"id": "x", "name": "X", "kind": "exe"}])
            assert wait_for(lambda: got)
        assert got == [("bedroom", [good])]
        assert caplog.text.count("dropped") == 1
    finally:
        disconnect(*made)


def test_apps_that_are_not_a_list_are_ignored(caplog):
    made = connect(opens=True)
    satellite, fake, serving = made
    try:
        got = []
        satellite.on_apps = lambda name, apps: got.append(apps)
        say_json(fake, "apps", {"id": "x"})
        fake.say("apps", b"not json")
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
        assert got == []
    finally:
        disconnect(*made)


def test_apps_ignored_without_opens(pair, caplog):
    satellite, fake, serving = pair
    got = []
    satellite.on_apps = lambda name, apps: got.append(apps)
    with caplog.at_level(logging.WARNING):
        say_json(fake, "apps", [{"id": "firefox", "name": "Firefox", "kind": "app"}])
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
    assert got == []
    assert "without saying it opens" in caplog.text


def test_windows_passed_on_validated():
    made = connect(opens=True)
    satellite, fake, serving = made
    try:
        got = []
        satellite.on_windows = lambda name, windows: got.append((name, windows))
        say_json(fake, "windows", ["Calculator", 5, "x" * 201, "Notepad"])
        assert wait_for(lambda: got)
        assert got == [("bedroom", ["Calculator", "Notepad"])]
    finally:
        disconnect(*made)


def test_windows_ignored_without_opens(pair):
    satellite, fake, serving = pair
    got = []
    satellite.on_windows = lambda name, windows: got.append(windows)
    say_json(fake, "windows", ["Calculator"])
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert got == []


def ask_in_thread(satellite, results, *args, **kwargs):
    thread = threading.Thread(target=lambda: results.append(satellite.ask_computer(*args, **kwargs)))
    thread.start()
    return thread


def test_ask_computer_answered(pair):
    satellite, fake, serving = pair
    results = []
    thread = ask_in_thread(satellite, results, "open", wait=5, app="fortnite")
    assert wait_for(lambda: fake.messages("computer"))
    [message] = fake.messages("computer")
    assert message["action"] == "open" and message["app"] == "fortnite"
    fake.say("computer_done", id=message["id"], said="Opening Fortnite.")
    thread.join(5)
    assert results == [{"said": "Opening Fortnite."}]
    assert satellite._note_waits == {}


def test_ask_computer_sends_a_field_called_kind(pair):
    # The Mac's power words carry kind="lock"; it once clashed with _ask's own kind (TypeError).
    satellite, fake, serving = pair
    results = []
    thread = ask_in_thread(satellite, results, "power", wait=5, kind="lock")
    assert wait_for(lambda: fake.messages("computer"))
    [message] = fake.messages("computer")
    assert message["action"] == "power" and message["kind"] == "lock"
    fake.say("computer_done", id=message["id"], said="Locking the Mac.")
    thread.join(5)
    assert results == [{"said": "Locking the Mac."}]


def test_ask_computer_passes_on_the_volume_and_error_fields(pair):
    satellite, fake, serving = pair
    results = []
    thread = ask_in_thread(satellite, results, "volume", wait=5, level=30)
    assert wait_for(lambda: fake.messages("computer"))
    fake.say("computer_done", id=fake.messages("computer")[0]["id"], level=30, muted=False, error="Nope.")
    thread.join(5)
    assert results == [{"level": 30, "muted": False, "error": "Nope."}]


def test_ask_ends_when_lost(pair):
    satellite, fake, serving = pair
    results = []
    started = time.monotonic()
    thread = ask_in_thread(satellite, results, "close_front", wait=30)
    assert wait_for(lambda: fake.messages("computer"))
    satellite._lost()
    thread.join(5)
    assert results == [None]
    assert time.monotonic() - started < 1


def test_ask_computer_late_answer_ignored(pair):
    satellite, fake, serving = pair
    assert satellite.ask_computer("close_front", wait=0.2) is None
    id = fake.messages("computer")[0]["id"]
    fake.say("computer_done", id=id, said="Closed.")
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert satellite._note_waits == {}


def test_computer_and_note_waits_are_told_apart(pair):
    satellite, fake, serving = pair
    results = []
    thread = ask_in_thread(satellite, results, "close_front", wait=0.3)
    assert wait_for(lambda: fake.messages("computer"))
    # A note's answer is no answer to the computer request.
    fake.say("note_saved", id=fake.messages("computer")[0]["id"], file="x.txt")
    thread.join(5)
    assert results == [None]


def test_ask_computer_for_a_satellite_which_has_gone_isnt_waited_for(pair):
    satellite, fake, serving = pair
    satellite.close()
    started = time.monotonic()
    assert satellite.ask_computer("close_front", wait=30) is None
    assert time.monotonic() - started < 2
    assert fake.messages("computer") == []


def ask_feishin_in_thread(satellite, results, *args, **kwargs):
    thread = threading.Thread(target=lambda: results.append(satellite.ask_feishin(*args, **kwargs)))
    thread.start()
    return thread


def test_ask_feishin_returns_the_done_answer(pair):
    satellite, fake, serving = pair
    results = []
    thread = ask_feishin_in_thread(satellite, results, "play_songs", wait=5, ids=["a", "b"], index=1, position=3.5)
    assert wait_for(lambda: fake.messages("feishin"))
    [message] = fake.messages("feishin")
    assert message["action"] == "play_songs" and message["ids"] == ["a", "b"]
    assert message["index"] == 1 and message["position"] == 3.5
    fake.say("feishin_done", id=message["id"], ok=True)
    thread.join(5)
    assert results == [{"ok": True}]
    assert satellite._note_waits == {}


def test_ask_feishin_add_songs_is_sent_with_its_ids(pair):
    satellite, fake, serving = pair
    results = []
    thread = ask_feishin_in_thread(satellite, results, "add_songs", wait=5, ids=["a", "b"])
    assert wait_for(lambda: fake.messages("feishin"))
    [message] = fake.messages("feishin")
    assert message["action"] == "add_songs" and message["ids"] == ["a", "b"]
    fake.say("feishin_done", id=message["id"], ok=True)
    thread.join(5)
    assert results == [{"ok": True}]


def test_ask_feishin_takes_a_chunk_of_ids_and_refuses_more(pair):
    satellite, fake, serving = pair
    results = []
    ids = [f"{n:022d}" for n in range(protocol.FEISHIN_CHUNK)]
    # A whole chunk of real-length ids fits a line, for each of the two actions which carry ids.
    for action, fields in (("play_songs", {"index": 0, "position": 0.0}), ("add_songs", {})):
        thread = ask_feishin_in_thread(satellite, results, action, wait=5, ids=ids, **fields)
        assert wait_for(lambda: len(fake.messages("feishin")) == len(results) + 1)
        fake.say("feishin_done", id=fake.messages("feishin")[-1]["id"], ok=True)
        thread.join(5)
    assert results == [{"ok": True}, {"ok": True}]
    sent = len(fake.messages("feishin"))
    # One more is too many, though short enough for a line.
    for action, fields in (("play_songs", {"index": 0, "position": 0.0}), ("add_songs", {})):
        with pytest.raises(ValueError):
            satellite.ask_feishin(action, wait=0.2, ids=["x"] * (protocol.FEISHIN_CHUNK + 1), **fields)
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert len(fake.messages("feishin")) == sent


def test_ask_feishin_passes_on_the_problem(pair):
    satellite, fake, serving = pair
    results = []
    thread = ask_feishin_in_thread(satellite, results, "pause", wait=5)
    assert wait_for(lambda: fake.messages("feishin"))
    fake.say("feishin_done", id=fake.messages("feishin")[0]["id"], ok=False, problem="closed")
    thread.join(5)
    assert results == [{"ok": False, "problem": "closed"}]


def test_ask_feishin_takes_an_unknown_problem_as_failed_and_drops_a_nonsense_answer(pair):
    satellite, fake, serving = pair
    results = []
    thread = ask_feishin_in_thread(satellite, results, "pause", wait=5)
    assert wait_for(lambda: fake.messages("feishin"))
    id = fake.messages("feishin")[0]["id"]
    # Not an answer: ok isn't true or false, so it is dropped and the wait goes on.
    fake.say("feishin_done", id=id, ok="yes")
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert results == []
    fake.say("feishin_done", id=id, ok=False, problem="bad password")
    thread.join(5)
    assert results == [{"ok": False, "problem": "failed"}]


def test_ask_feishin_none_when_the_satellite_goes(pair):
    satellite, fake, serving = pair
    results = []
    started = time.monotonic()
    thread = ask_feishin_in_thread(satellite, results, "next", wait=30)
    assert wait_for(lambda: fake.messages("feishin"))
    satellite._lost()
    thread.join(5)
    assert results == [None]
    assert time.monotonic() - started < 1
    # And one asked of a satellite which has gone isn't sent.
    assert satellite.ask_feishin("next", wait=30) is None
    assert len(fake.messages("feishin")) == 1


def test_ask_feishin_none_when_there_is_no_answer_in_time_and_a_late_one_is_ignored(pair):
    satellite, fake, serving = pair
    assert satellite.ask_feishin("resume", wait=0.2) is None
    fake.say("feishin_done", id=fake.messages("feishin")[0]["id"], ok=True)
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert satellite._note_waits == {}


def test_a_feishin_answer_is_no_answer_to_a_computer_request(pair):
    satellite, fake, serving = pair
    results = []
    thread = ask_in_thread(satellite, results, "close_front", wait=0.3)
    assert wait_for(lambda: fake.messages("computer"))
    fake.say("feishin_done", id=fake.messages("computer")[0]["id"], ok=True)
    thread.join(5)
    assert results == [None]


def test_ask_feishin_refuses_unknown_action(pair):
    satellite, fake, serving = pair
    with pytest.raises(ValueError):
        satellite.ask_feishin("stop", wait=0.2)
    # Not one of the computer's either.
    with pytest.raises(ValueError):
        satellite.ask_feishin("open", wait=0.2)
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert fake.messages("feishin") == []
    assert satellite._note_waits == {}


def test_ask_feishin_refuses_a_message_too_long_for_a_line(pair):
    # The satellite takes a line only protocol.MAX_LINE long and drops the link on a longer one.
    satellite, fake, serving = pair
    with pytest.raises(ValueError):
        satellite.ask_feishin("play_songs", wait=0.2, ids=["x" * 22] * 400, index=0, position=0)
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert fake.messages("feishin") == []


def test_ask_feishin_refuses_a_few_ids_too_long_for_a_line(pair):
    satellite, fake, serving = pair
    with pytest.raises(ValueError):
        satellite.ask_feishin("add_songs", wait=0.2, ids=["x" * 100] * 50)
    assert fake.messages("feishin") == []


def test_the_satellite_says_it_can_drive_feishin():
    ours, theirs = socket.socketpair()
    try:
        assert RemoteSatellite(satellite_link.Stream(ours), dict(HELLO, feishin=True)).feishin is True
        assert RemoteSatellite(satellite_link.Stream(ours), dict(HELLO)).feishin is False
    finally:
        ours.close()
        theirs.close()


def test_what_the_satellite_listens_for_is_kept_as_it_said():
    ours, theirs = socket.socketpair()
    try:
        said = RemoteSatellite(satellite_link.Stream(ours), dict(HELLO, wake_word="Hey Jarvis", wake_stand_in=True))
        assert (said.wake_word, said.wake_stand_in) == ("Hey Jarvis", True)
        # One which doesn't say - an older one, or one pressed to talk.
        unsaid = RemoteSatellite(satellite_link.Stream(ours), dict(HELLO))
        assert (unsaid.wake_word, unsaid.wake_stand_in) == (None, False)
        # Whether it has a voice check, which one that doesn't say is not taken to lack.
        assert RemoteSatellite(satellite_link.Stream(ours), dict(HELLO, checks_voice=False)).checks_voice is False
        assert RemoteSatellite(satellite_link.Stream(ours), dict(HELLO, checks_voice=True)).checks_voice is True
        assert unsaid.checks_voice is None
    finally:
        ours.close()
        theirs.close()


def test_whether_the_satellites_computer_slept_is_kept_as_it_said():
    ours, theirs = socket.socketpair()
    try:
        assert RemoteSatellite(satellite_link.Stream(ours), dict(HELLO, slept=True)).slept is True
        # One which doesn't say was awake all along, as far as the brain knows.
        assert RemoteSatellite(satellite_link.Stream(ours), dict(HELLO)).slept is False
    finally:
        ours.close()
        theirs.close()


FEISHIN_STATE = {"song": {"id": "s1", "title": "Song", "artist": "Artist", "album": "Album", "duration": 215.5},
                 "playing": True, "position": 12.25, "volume": 40, "shuffle": False, "repeat": "off",
                 "queue": ["s0", "s1"], "index": 1, "start": 5, "length": 30}


def test_feishin_state_push_calls_the_listener():
    satellite, fake, serving = connect(feishin=True)
    try:
        heard = []
        satellite.on_feishin_state = heard.append
        assert satellite.feishin_state is None
        fake.say("feishin_state", state=FEISHIN_STATE)
        assert wait_for(lambda: heard)
        assert heard == [FEISHIN_STATE] and satellite.feishin_state == FEISHIN_STATE
        # No connection to Feishin is said as None, and replaces what was known.
        fake.say("feishin_state", state=None)
        assert wait_for(lambda: len(heard) == 2)
        assert heard[1] is None and satellite.feishin_state is None
    finally:
        disconnect(satellite, fake, serving)


def test_a_malformed_feishin_state_is_dropped_and_the_last_kept(caplog):
    satellite, fake, serving = connect(feishin=True)
    try:
        heard = []
        satellite.on_feishin_state = heard.append
        fake.say("feishin_state", state=FEISHIN_STATE)
        assert wait_for(lambda: heard)
        fake.say("feishin_state", state=dict(FEISHIN_STATE, position="soon"))
        fake.say("feishin_state")
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
        assert heard == [FEISHIN_STATE] and satellite.feishin_state == FEISHIN_STATE
        assert len([r for r in caplog.records if "feishin_state" in r.getMessage()]) == 2
    finally:
        disconnect(satellite, fake, serving)


def test_a_feishin_state_from_a_satellite_which_didnt_say_it_drives_feishin_is_dropped(caplog):
    satellite, fake, serving = connect()
    try:
        heard = []
        satellite.on_feishin_state = heard.append
        fake.say("feishin_state", state=FEISHIN_STATE)
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
        assert heard == [] and satellite.feishin_state is None
        assert any("feishin_state" in r.getMessage() for r in caplog.records)
    finally:
        disconnect(satellite, fake, serving)


def test_a_feishin_state_with_no_listener_is_still_kept():
    satellite, fake, serving = connect(feishin=True)
    try:
        fake.say("feishin_state", state=FEISHIN_STATE)
        assert wait_for(lambda: satellite.feishin_state == FEISHIN_STATE)
    finally:
        disconnect(satellite, fake, serving)


def _ask_approval_on_thread(satellite, id="a1", description="Remove the dentist", wait=5):
    """Asks for an approval on a thread of its own, returning the thread and the list its result goes in."""
    results = []
    thread = threading.Thread(target=lambda: results.append(satellite.ask_approval(id, description, wait)))
    thread.start()
    return thread, results


def test_the_satellite_says_it_approves():
    made = connect(approves=True)
    try:
        assert made[0].approves is True
    finally:
        disconnect(*made)
    made = connect()
    try:
        assert made[0].approves is False
    finally:
        disconnect(*made)


@pytest.mark.parametrize("approved", [True, False])
def test_ask_approval_sends_the_description_and_gives_the_answer(pair, approved):
    satellite, fake, serving = pair
    thread, results = _ask_approval_on_thread(satellite)
    assert wait_for(lambda: fake.messages("approval"))

    (message,) = fake.messages("approval")
    assert message["id"] == "approval-a1" and message["description"] == "Remove the dentist"
    fake.say("approval_answer", id="approval-a1", approved=approved)
    thread.join(5)

    assert results == [approved]
    assert satellite._note_waits == {}


def test_an_answer_for_an_id_never_asked_is_dropped(pair, caplog):
    satellite, fake, serving = pair
    thread, results = _ask_approval_on_thread(satellite, wait=0.3)
    assert wait_for(lambda: fake.messages("approval"))
    with caplog.at_level(logging.WARNING):
        fake.say("approval_answer", id="approval-other", approved=True)
        # A note's or computer's id isn't an approval's either.
        fake.say("approval_answer", id="note-1", approved=True)
        thread.join(5)
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
    assert results == [None]
    assert len([r for r in caplog.records if "approval" in r.getMessage()]) == 2


def test_an_answer_counts_once(pair, caplog):
    satellite, fake, serving = pair
    thread, results = _ask_approval_on_thread(satellite)
    assert wait_for(lambda: fake.messages("approval"))
    fake.say("approval_answer", id="approval-a1", approved=True)
    thread.join(5)
    with caplog.at_level(logging.WARNING):
        fake.say("approval_answer", id="approval-a1", approved=False)
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
    assert results == [True]
    assert len([r for r in caplog.records if "approval" in r.getMessage()]) == 1


def test_a_withdrawal_ends_the_wait_at_once(pair, caplog):
    satellite, fake, serving = pair
    started = time.monotonic()
    thread, results = _ask_approval_on_thread(satellite, wait=30)
    assert wait_for(lambda: fake.messages("approval"))

    satellite.withdraw_approval("a1")
    thread.join(5)

    assert results == [None] and time.monotonic() - started < 1
    assert satellite._note_waits == {}
    with caplog.at_level(logging.WARNING):
        fake.say("approval_answer", id="approval-a1", approved=True)
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
    assert len([r for r in caplog.records if "approval" in r.getMessage()]) == 1


def test_no_answer_in_time_or_gone_gives_none(pair):
    satellite, fake, serving = pair
    started = time.monotonic()
    assert satellite.ask_approval("a1", "Remove it", 0.2) is None
    assert 0.2 <= time.monotonic() - started < 2

    thread, results = _ask_approval_on_thread(satellite, id="a2", wait=30)
    assert wait_for(lambda: len(fake.messages("approval")) == 2)
    satellite.close()
    thread.join(5)
    assert results == [None]
    assert time.monotonic() - started < 5
    assert satellite._note_waits == {}


def test_withdraw_sends_the_id(pair):
    satellite, fake, serving = pair
    assert satellite.withdraw_approval("a1") is True
    assert wait_for(lambda: fake.messages("approval_withdraw"))
    assert fake.messages("approval_withdraw") == [{"type": "approval_withdraw", "id": "approval-a1"}]


def test_withdraw_never_waits(pair):
    satellite, fake, serving = pair
    started = time.monotonic()
    satellite.withdraw_approval("a1")
    assert time.monotonic() - started < 1


def test_an_approval_already_withdrawn_isnt_sent(pair):
    satellite, fake, serving = pair
    satellite.withdraw_approval("a1")
    started = time.monotonic()

    assert satellite.ask_approval("a1", "Remove it", 30) is None

    assert time.monotonic() - started < 2
    assert fake.messages("approval") == []


def test_only_the_last_fifty_withdrawn_are_remembered(pair):
    satellite, fake, serving = pair
    for number in range(60):
        satellite.withdraw_approval(f"w{number}")
    assert len(satellite._withdrawn) == 50
    # The oldest is forgotten, so is asked again; the newest isn't.
    assert satellite.ask_approval("w0", "x", 0.05) is None
    assert len(fake.messages("approval")) == 1
    assert satellite.ask_approval("w59", "x", 0.05) is None
    assert len(fake.messages("approval")) == 1


@pytest.mark.parametrize("approved", ["yes", 1, 0, None])
def test_an_answer_which_isnt_true_or_false_is_dropped(pair, caplog, approved):
    satellite, fake, serving = pair
    thread, results = _ask_approval_on_thread(satellite, wait=0.3)
    assert wait_for(lambda: fake.messages("approval"))
    with caplog.at_level(logging.WARNING):
        fake.say("approval_answer", id="approval-a1", approved=approved)
        thread.join(5)
    assert results == [None]
    assert "approval" in caplog.text


def test_a_pc_prompt_left_at_a_timeout_is_withdrawn(pair, tmp_path):
    """
    End to end, with the real clock: the PC's own wait and the service's waiter both end at
    the request's expiry, and when the PC's ends first no settle withdraws its prompt - so the
    prompt's own thread does. Nothing waits on the request here until after, so it's always so.
    """
    from voice_assistant.approvals import Approvals
    from voice_assistant.passkeys import PasskeyStore

    satellite, fake, serving = pair
    service = Approvals(lambda: {}, PasskeyStore(str(tmp_path / "passkeys.json")), approvers=lambda: [satellite])
    # A wait of under a second, not the settings' whole minutes.
    service._minutes = lambda name, default: 0.01 if name == "wait_minutes" else default
    try:
        request = service.request("Remove 'Dentist'")
        assert request.asked == ("bedroom",)
        assert wait_for(lambda: fake.messages("approval"))
        [asked] = fake.messages("approval")
        assert wait_for(lambda: fake.messages("approval_withdraw"))
        assert [each["id"] for each in fake.messages("approval_withdraw")] == [asked["id"]]
        assert request.outcome is None
        assert service.wait(request) == "timeout"
    finally:
        service.stop()


VERSION = "a" * 40


def test_the_hello_s_version_and_nonces_are_kept():
    ours, theirs = socket.socketpair()
    try:
        said = RemoteSatellite(satellite_link.Stream(ours), dict(
            HELLO, version=VERSION, updates=True, update_format="zip", nonces=("1" * 32, "2" * 32)))
        assert said.version == VERSION and said.updates is True and said.update_format == "zip"
        assert said.nonces == ("1" * 32, "2" * 32)
        silent = RemoteSatellite(satellite_link.Stream(ours), dict(HELLO))
        assert silent.version is None and silent.updates is False
        assert silent.update_format is None and silent.nonces is None
    finally:
        ours.close()
        theirs.close()


def test_an_update_goes_in_chunks_inside_a_payload(pair):
    satellite, fake, serving = pair
    archive = bytes(range(256)) * (600 * 4)
    assert len(archive) == 600 * 1024
    assert satellite.send_update(VERSION, "zip", archive, "p" * 64, True) is True
    assert wait_for(lambda: fake.messages("update_end"))
    offer, = fake.messages("update_offer")
    assert set(offer) - {"type", "bytes"} == set(protocol.FROZEN_UPDATE_MESSAGES["update_offer"]["fields"])
    assert (offer["version"], offer["format"], offer["size"], offer["chunks"], offer["retry"]) == (
        VERSION, "zip", len(archive), 3, True)
    chunks = fake.messages("update_chunk")
    assert [chunk["index"] for chunk in chunks] == [0, 1, 2]
    assert all(set(chunk) - {"type", "bytes"} == {"id", "index"} for chunk in chunks)
    pieces = fake.payloads("update_chunk")
    assert all(len(piece) <= protocol.UPDATE_CHUNK for piece in pieces)
    # Compared first: pytest would otherwise work out how 600 KB differ, which can run for hours.
    same = b"".join(pieces) == archive
    assert same
    end, = fake.messages("update_end")
    assert {offer["id"]} == {chunk["id"] for chunk in chunks} == {end["id"]}
    assert offer["id"].startswith("update-")


def _slow_tcp_pair(rate_per_read: int, pause: float):
    """
    A TCP connection on this machine whose far end reads slowly and steadily - rate_per_read bytes
    every pause seconds - with small buffers at both ends, as a slow link is to the brain. Returns
    the brain's socket, what the far end has read so far, and its reading thread.
    """
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    ours = socket.socket()
    # Small and fixed, so the kernel doesn't grow them and take the whole update at once.
    ours.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 8192)
    ours.connect(listener.getsockname())
    theirs, _ = listener.accept()
    listener.close()
    theirs.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8192)
    read = bytearray()

    def drain():
        while True:
            data = theirs.recv(rate_per_read)
            if not data:
                break
            read.extend(data)
            time.sleep(pause)
        theirs.close()

    reading = threading.Thread(target=drain, daemon=True)
    reading.start()
    return ours, read, reading


def test_an_update_reaches_a_satellite_whose_link_is_slower_than_a_chunk_in_one_sends_time(monkeypatch):
    # About 200 KB a second: a 256 KB chunk can't go in one send's half second, but a little of
    # it goes in every moment, so the transfer is only slow, never cut off.
    from voice_assistant.update_receive import UpdateReceiver
    ours, read, reading = _slow_tcp_pair(4096, 0.02)
    ours.settimeout(0.5)
    satellite = RemoteSatellite(satellite_link.Stream(ours), dict(HELLO))
    archive = bytes(range(256)) * ((protocol.UPDATE_CHUNK + 5000) // 256)
    nonces = ("1" * 32, "2" * 32)
    proof = protocol.update_proof("secret", *nonces, VERSION, "zip", archive)
    try:
        assert satellite.send_update(VERSION, "zip", archive, proof, False) is True
    finally:
        ours.close()
    reading.join(30)
    # Today's satellite takes it: the same messages, the offer's chunks the archive over UPDATE_CHUNK.
    stream = io.BytesIO(bytes(read))
    receiver = UpdateReceiver("secret", "zip")
    offer, _ = protocol.receive(stream)
    assert offer["chunks"] == 2
    receiver.offer(offer, nonces)
    for _ in range(2):
        receiver.chunk(*protocol.receive(stream))
    verified = receiver.end(protocol.receive(stream)[0])
    # Compared first: pytest would otherwise work out how a quarter of a megabyte differs.
    same = verified.archive == archive
    assert same and verified.version == VERSION
    assert stream.read() == b""


class BreaksAfter(Breakable):
    """A stream which takes some writes, then fails as a hung-up connection does."""

    def __init__(self, good):
        super().__init__()
        self.good = good
        self.written = 0

    def write(self, data):
        if self.written >= self.good:
            raise BrokenPipeError("hung up")
        self.written += 1


def test_a_lost_satellite_stops_the_update_part_way():
    stream = BreaksAfter(2)
    satellite = RemoteSatellite(stream, dict(HELLO))
    archive = b"x" * (3 * protocol.UPDATE_CHUNK)
    assert satellite.send_update(VERSION, "zip", archive, "p" * 64, False) is False
    # The offer and the first slice of a chunk went; nothing was tried after the failure.
    assert stream.written == 2


def say_update_result(fake, **fields):
    fake.say("update_result", **{"version": VERSION, "ok": True, **fields})


def test_an_update_result_reaches_the_brain(pair):
    satellite, fake, serving = pair
    got = []
    satellite.on_update_result = lambda name, result: got.append((name, result))
    needs = [{"why": "git is old", "command": "sudo apt install git"}]
    say_update_result(fake, ok=False, error="it broke", needs_you=needs)
    assert wait_for(lambda: got)
    assert got == [("bedroom", {"version": VERSION, "ok": False, "error": "it broke", "needs_you": needs})]


@pytest.mark.parametrize("fields", [
    {"version": "nope"},
    {"version": VERSION.upper()},
    {"ok": "yes"},
    {"ok": 1},
    {"needs_you": "run it"},
    {"needs_you": [{"why": "a", "command": 5}]},
    {"needs_you": [{"why": "a", "command": "b"}] * 4},
])
def test_a_nonsense_update_result_is_dropped(pair, caplog, fields):
    satellite, fake, serving = pair
    got = []
    satellite.on_update_result = lambda name, result: got.append(result)
    with caplog.at_level(logging.WARNING):
        say_update_result(fake, **fields)
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
    assert got == []
    assert "update_result" in caplog.text


def test_a_long_error_is_cut(pair):
    satellite, fake, serving = pair
    got = []
    satellite.on_update_result = lambda name, result: got.append(result)
    needs = [{"why": "w" * 500, "command": "c" * 500}]
    say_update_result(fake, ok=False, error="e" * 1000, needs_you=needs)
    assert wait_for(lambda: got)
    assert got[0]["error"] == "e" * protocol.MOST_UPDATE_ERROR
    assert got[0]["needs_you"] == [{"why": "w" * 200, "command": "c" * 200}]


def test_installing_reaches_the_brain(pair):
    satellite, fake, serving = pair
    got = []
    satellite.on_update_installing = lambda name, version: got.append((name, version))
    fake.say("update_installing", version="nope")
    fake.say("update_installing", version=VERSION)
    assert wait_for(lambda: got)
    assert got == [("bedroom", VERSION)]


# What a phone needs for a drive

def test_the_satellite_says_whether_it_is_on_a_drive():
    for said, drive in (({"machine": "phone", "drive": "car"}, "car"), ({"machine": "phone"}, None)):
        made = connect(**said)
        try:
            assert made[0].drive == drive
        finally:
            disconnect(*made)


@pytest.fixture
def phone():
    made = connect(machine="phone")
    yield made
    disconnect(*made)


def test_a_wake_word_file_asked_for_is_passed_on_and_answered_a_piece_at_a_time(phone):
    satellite, fake, _ = phone
    # The most there is in one, which takes many writes.
    piece = bytes(range(256)) * 1024
    satellite.on_wake_file = lambda name, start: satellite.send_wake_file(name, start, piece if start == 0 else None)
    fake.say("wake_file", name="hey_nova.onnx", **{"from": 0})
    fake.say("wake_file", name="hey_nova.onnx", **{"from": 5})
    assert wait_for(lambda: len(fake.messages("wake_file")) == 2)
    assert fake.messages("wake_file") == [
        {"type": "wake_file", "name": "hey_nova.onnx", "from": 0, "bytes": len(piece)},
        {"type": "wake_file", "name": "hey_nova.onnx", "problem": "gone"}]
    assert fake.payloads("wake_file") == [piece, b""]


@pytest.mark.parametrize("fields", [{}, {"name": "a"}, {"from": 0}, {"name": 7, "from": 0}, {"name": "a", "from": "0"},
                                    {"name": "a", "from": True}, {"name": "a", "from": 1.5}, {"name": "a" * 201, "from": 0}])
def test_a_wake_word_file_asked_for_senselessly_is_dropped(phone, caplog, fields):
    satellite, fake, _ = phone
    asked = []
    satellite.on_wake_file = lambda *said: asked.append(said)
    fake.say("wake_file", **fields)
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert asked == [] and "makes no sense" in caplog.text


def test_only_a_phone_is_given_wake_word_files_or_heard_on_bluetooth(pair):
    satellite, fake, _ = pair
    heard = []
    satellite.on_wake_file = satellite.on_bluetooth = lambda *said: heard.append(said)
    fake.say("wake_file", name="hey_nova.onnx", **{"from": 0})
    say_json(fake, "bluetooth", [{"id": "00112233445566aa", "name": "Example Car"}])
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert heard == []


def test_a_phones_bluetooth_devices_are_passed_on_and_never_logged(phone, caplog):
    satellite, fake, _ = phone
    got = []
    satellite.on_bluetooth = lambda name, devices: got.append((name, devices))
    good = {"id": "00112233445566aa", "name": "Example Car"}
    with caplog.at_level(logging.DEBUG):
        say_json(fake, "bluetooth", [{**good, "address": "x"}, {"id": "00:11:22:33:44:55", "name": "Example Address"},
                                     {"id": "00112233445566AA", "name": "Example Capitals"},
                                     {"id": good["id"], "name": ""}, {"id": good["id"], "name": 7}, "Example Text"])
        fake.say("bluetooth", b"Example rubbish")
        say_json(fake, "bluetooth", {"Example": "map"})
        say_json(fake, "bluetooth", [{"id": f"{number:016x}", "name": f"Example {number}"} for number in range(60)])
        fake.say("ping")
        assert wait_for(lambda: fake.messages("pong"))
    assert got[0] == ("bedroom", [good])
    # No more than the fifty there may be, and neither of the two which weren't lists.
    assert len(got) == 2 and len(got[1][1]) == 50
    assert "Example" not in caplog.text


# Where a phone is, and a journey opened on it - see docs/decisions/0058. The place is in the middle of the North Sea.
SEA = {"latitude": 55.5, "longitude": 3.25, "accuracy": 12.5, "age": 1.5}


@pytest.fixture
def journey_phone():
    made = connect(machine="phone", app=7)
    yield made
    disconnect(*made)


@pytest.mark.parametrize("hello, knows", [
    ({"machine": "phone", "app": 7}, True), ({"machine": "phone", "app": 8}, True), ({"machine": "phone", "app": 6}, False),
    ({"machine": "phone"}, False), ({"machine": "mac", "app": 7}, False), ({}, False)])
def test_only_a_phone_with_an_app_which_knows_of_journeys_is_asked_about_them(hello, knows):
    made = connect(**hello)
    try:
        assert made[0].knows_journeys is knows
    finally:
        disconnect(*made)


def _asked(ask, *args, **kwargs):
    """Asks a phone something on a thread of its own, and gives the thread and the list its answer comes in."""
    results = []
    thread = threading.Thread(target=lambda: results.append(ask(*args, **kwargs)))
    thread.start()
    return thread, results


def test_a_phone_is_asked_where_it_is_and_answers_once(journey_phone, caplog):
    satellite, fake, serving = journey_phone
    with caplog.at_level(logging.DEBUG):
        thread, results = _asked(satellite.ask_where, wait=5)
        assert wait_for(lambda: fake.messages("where"))
        [asked] = fake.messages("where")
        assert set(asked) == {"type", "id"}
        # An answer to another question is none to this.
        fake.say("here", id="where-0", **SEA)
        fake.say("here", id=asked["id"], **SEA)
        fake.say("here", id=asked["id"], problem="off")
        thread.join(5)
    assert results == [SEA] and satellite._note_waits == {}
    # It is nowhere on the satellite, nor in the log.
    assert "55.5" not in caplog.text and "3.25" not in caplog.text
    assert "55.5" not in str(vars(satellite))


def test_the_street_is_asked_for_only_when_it_is_wanted(journey_phone):
    satellite, fake, serving = journey_phone
    thread, results = _asked(satellite.ask_where, name=True, wait=5)
    assert wait_for(lambda: fake.messages("where"))
    assert fake.messages("where")[0]["name"] is True
    fake.say("here", id=fake.messages("where")[0]["id"], place="Example Road, Sometown", **SEA)
    thread.join(5)
    assert results == [{**SEA, "place": "Example Road, Sometown"}]


def test_a_phone_which_never_says_where_it_is_is_given_up_on(journey_phone):
    satellite, fake, serving = journey_phone
    before = time.monotonic()
    assert satellite.ask_where(wait=0.2) is None
    assert time.monotonic() - before < 3
    assert protocol.WHERE_WAIT == 4
    # Late, it is dropped without a word.
    fake.say("here", id=fake.messages("where")[0]["id"], **SEA)
    # And one which goes meanwhile ends the wait at once.
    thread, results = _asked(satellite.ask_where, wait=30)
    assert wait_for(lambda: len(fake.messages("where")) == 2)
    fake.go()
    thread.join(5)
    assert results == [None]


@pytest.mark.parametrize("said, given", [
    ({"app": "waze", "shown": "open"}, {"app": "waze", "shown": "open", "on_top": True}),
    ({"app": "maps", "shown": "notification", "on_top": False}, {"app": "maps", "shown": "notification", "on_top": False}),
    ({"app": "waze", "shown": "dropped"}, {"app": "waze", "shown": "dropped", "on_top": True}),
    ({"app": "tiktok", "shown": "open"}, {"app": None, "shown": "none", "on_top": True}),
    ({"shown": 5, "app": "maps"}, {"app": None, "shown": "none", "on_top": True})])
def test_a_journey_is_opened_on_a_phone_which_says_what_came_of_it(journey_phone, said, given):
    satellite, fake, serving = journey_phone
    thread, results = _asked(satellite.open_journey, "waze", "Work", "driving", (55.25, 3.5), wait=5)
    assert wait_for(lambda: fake.messages("open_journey"))
    [asked] = fake.messages("open_journey")
    assert asked == {"type": "open_journey", "id": asked["id"], "app": "waze", "name": "Work", "mode": "driving",
                     "latitude": 55.25, "longitude": 3.5}
    fake.say("journey_opened", id=asked["id"], **said)
    thread.join(5)
    assert results == [given]


# A number called from a phone - see docs/decisions/0060. All numbers are Ofcom's for drama.

@pytest.mark.parametrize("hello, knows", [
    ({"machine": "phone", "app": 8}, True), ({"machine": "phone", "app": 9}, True), ({"machine": "phone", "app": 7}, False),
    ({"machine": "phone"}, False), ({"machine": "mac", "app": 8}, False), ({}, False)])
def test_only_a_phone_with_an_app_which_knows_of_calls_is_asked_for_one(hello, knows):
    made = connect(**hello)
    try:
        assert made[0].knows_calls is knows
    finally:
        disconnect(*made)


@pytest.mark.parametrize("said, given", [
    ("calling", "calling"), ("dialler", "dialler"), ("notification", "notification"), ("refused", "refused"),
    ("none", "none"), ("dropped", "dropped"), ("late", "late"), ("ringing", "none"), (5, "none"), (None, "none")])
def test_a_number_is_called_by_a_phone_which_says_what_came_of_it(music_phone, caplog, monkeypatch, said, given):
    satellite, fake, serving = music_phone
    monkeypatch.setattr(remote, "wall_clock", lambda: 1000.6)
    with caplog.at_level(logging.DEBUG):
        thread, results = _asked(satellite.call, "01914980123", "Example Sports Centre", wait=5)
        assert wait_for(lambda: fake.messages("call"))
        [asked] = fake.messages("call")
        assert asked == {"type": "call", "id": asked["id"], "number": "01914980123", "until": 1008, "name": "Example Sports Centre"}
        fake.say("call_done", id=asked["id"], did=said)
        # Said again it is nothing to anybody.
        fake.say("call_done", id=asked["id"], did="calling")
        thread.join(5)
    assert results == [given]
    assert "4980123" not in caplog.text and "Example Sports" not in caplog.text


def test_a_phone_which_goes_after_the_yes_isnt_asked_to_call_once_it_is_back(music_phone):
    satellite, fake, serving = music_phone
    thread, results = _asked(satellite.call, "01914980123", wait=30)
    assert wait_for(lambda: fake.messages("call"))
    fake.go()
    thread.join(5)
    assert results == [None]
    # Nor is one asked for on the connection which is gone kept for the next.
    assert satellite.call("01914980123", wait=5) is None and len(fake.messages("call")) == 1


# The music on a phone - see docs/decisions/0059. Nobody has made the song.
PLAYS = {"access": True, "app": "app.symfonik.music.player", "symfonium": True, "title": "Example Song",
         "artist": "The Examples", "album": "Made Up", "duration": 240000, "position": 61250, "playing": True}


@pytest.fixture
def music_phone():
    made = connect(machine="phone", app=8)
    yield made
    disconnect(*made)


@pytest.mark.parametrize("hello, knows", [
    ({"machine": "phone", "app": 8}, True), ({"machine": "phone", "app": 9}, True), ({"machine": "phone", "app": 7}, False),
    ({"machine": "phone"}, False), ({"machine": "mac", "app": 8}, False), ({}, False)])
def test_only_a_phone_with_an_app_which_knows_of_players_is_asked_about_them(hello, knows):
    made = connect(**hello)
    try:
        assert made[0].knows_player is knows
        assert made[0].player is None
    finally:
        disconnect(*made)


def test_a_phone_says_what_plays_as_it_is_asked_and_at_each_change_and_none_of_it_is_logged(music_phone, caplog):
    satellite, fake, serving = music_phone
    heard = []
    satellite.on_player = lambda name, player: heard.append((name, player))
    with caplog.at_level(logging.DEBUG):
        thread, results = _asked(satellite.ask_player, wait=5)
        assert wait_for(lambda: fake.messages("player_ask"))
        [asked] = fake.messages("player_ask")
        assert set(asked) == {"type", "id"}
        # A change which crosses the question isn't its answer.
        fake.say("player", **{**PLAYS, "title": "Example Before"})
        fake.say("player", id=asked["id"], **PLAYS)
        thread.join(5)
        [answer] = results
        assert {key: value for key, value in answer.items() if key != "said"} == {**PLAYS, "hushed": False}
        assert abs(answer["said"] - time.monotonic()) < 5
        fake.say("player", **{**PLAYS, "title": "Example After", "playing": False})
        assert wait_for(lambda: len(heard) == 3)
    assert [player["title"] for _, player in heard] == ["Example Before", "Example Song", "Example After"]
    assert satellite.player is heard[-1][1] and heard[-1][0] == "bedroom"
    assert "Example" not in caplog.text and "Made Up" not in caplog.text
    # Spoken of by the user, the phone may ask him for the access.
    assert satellite.ask_player(wanted=True, wait=0) is None
    assert wait_for(lambda: len(fake.messages("player_ask")) == 2)
    assert fake.messages("player_ask")[1]["wanted"] is True


def test_only_a_phone_is_heard_on_what_plays(pair, caplog):
    satellite, fake, _ = pair
    fake.say("player", **PLAYS)
    fake.say("ping")
    assert wait_for(lambda: fake.messages("pong"))
    assert satellite.player is None
    assert "isn't a phone" in caplog.text and "Example" not in caplog.text


@pytest.mark.parametrize("said, given", [
    ({"ok": True}, {"ok": True}), ({"ok": True, "position": 64400}, {"ok": True, "position": 64400}),
    ({"ok": True, "position": -1}, {"ok": True}), ({"ok": False, "problem": "not_seen"}, {"ok": False, "problem": "not_seen"}),
    ({"ok": False, "problem": "asleep"}, {"ok": False, "problem": "refused"}), ({}, {"ok": False, "problem": "refused"})])
def test_a_phones_player_is_told_what_to_do_and_what_came_of_it_is_given(music_phone, said, given):
    satellite, fake, serving = music_phone
    thread, results = _asked(satellite.tell_player, "seek", to=61250, wait=5)
    assert wait_for(lambda: fake.messages("player_do"))
    [asked] = fake.messages("player_do")
    assert asked == {"type": "player_do", "id": asked["id"], "do": "seek", "to": 61250}
    fake.say("player_done", id=asked["id"], **said)
    thread.join(5)
    assert results == [given]


def test_a_playlist_is_waited_for_longer_than_the_phone_tries_and_its_names_always_fit(music_phone):
    satellite, fake, serving = music_phone
    assert protocol.PLAYLIST_WAIT > 12
    long = "\U0001F3B5" * 500
    song = {"title": long, "artist": long, "album": None, "duration": None}
    thread, results = _asked(satellite.play_playlist, long, {**song, "album": long}, at=10**9, age=10**6, wait=5)
    assert wait_for(lambda: fake.messages("player_play"))
    [asked] = fake.messages("player_play")
    assert len(json.dumps(asked)) < protocol.MAX_LINE
    assert asked["song"]["title"] == long[:80] and (asked["at"], asked["age"]) == (10**9, 10**6)
    fake.say("player_done", id=asked["id"], ok=True, position=5)
    thread.join(5)
    assert results == [{"ok": True, "position": 5}]
    # From the start of the song nothing is said of a place.
    assert satellite.play_playlist("From Nova", song, wait=0) is None
    assert wait_for(lambda: len(fake.messages("player_play")) == 2)
    asked = fake.messages("player_play")[1]
    assert "at" not in asked and "age" not in asked
    assert asked["song"]["album"] == "" and asked["song"]["duration"] is None


def test_a_phone_is_told_when_the_music_it_takes_is_paused(music_phone):
    satellite, fake, serving = music_phone
    song = {"title": "Example Song", "artist": "The Examples", "album": "Made Up", "duration": 200_000}
    satellite.play_playlist("From Nova", song, at=61250, wait=0)
    satellite.play_playlist("From Nova", song, at=61250, still=True, wait=0)
    assert wait_for(lambda: len(fake.messages("player_play")) == 2)
    first, second = fake.messages("player_play")
    # Only said of paused music, so an app which doesn't know the word is told no more than before.
    assert "still" not in first and second["still"] is True and second["at"] == 61250
