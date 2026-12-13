"""
Speech-to-Text Test
Checks that what speech models imagine in noise is thrown away, and that the brain's
Nemotron speech-to-text hears each recording as it's made, with a second model, Parakeet,
asked first when it hears nothing. Needs numpy installed (as it is on the Pi), and is
skipped anywhere it isn't. sherpa-onnx isn't, so it's faked.
"""

import sys
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")

from voice_assistant import speech_to_text


@pytest.mark.parametrize("heard", ["Thank you.", "Thanks for watching!", "you", "Bye."])
def test_known_hallucinations_are_thrown_away_when_theyre_all_there_is(heard):
    # A false wake word followed by a cough used to come back as "Thank you." and
    # be answered.
    assert speech_to_text._heard(heard, 0.1)["text"] == ""


@pytest.mark.parametrize("heard", ["Stop.", "Set a timer, thank you.", "Yes."])
def test_real_requests_are_kept(heard):
    assert speech_to_text._heard(heard, 0.1)["text"] == heard


def _pieces(*values):
    """Pieces of a recording, each 30ms long and all one value, as the microphone hands them over."""
    return [np.full(480, value, dtype=np.float32) for value in values]


# Nemotron, on the brain - it hears every satellite's recordings, as the backend did.

class FakeNemotron:
    """
    Stands in for Nemotron, hearing whatever the test sets. Each recording's stream is
    the list of pieces it was given, and every stream is kept.
    """

    def __init__(self, heard="Set a timer for ten minutes."):
        # What it hears in each recording - or, as a list, in each of them in turn,
        # where an exception is raised rather than heard.
        self.heard = heard
        self.streams = []
        self.finished = []
        # Set to an Event to keep it busy with each piece until the test lets it go,
        # or to an exception for the next piece to raise.
        self.busy = None
        self.fail = None
        # The words-so-far after each piece, as a list: the one at the stream's piece
        # count, or the last once it's past the end - or None to hear no words yet.
        self.script = None
        # The pieces, by their count in the stream, after which it works on what it has been
        # given (None for every piece), and the count each time its words are read.
        self.decodes = None
        self.read_at = []

    def start(self):
        self.streams.append([])
        return self.streams[-1]

    def add(self, stream, audio):
        if self.busy is not None:
            self.busy.wait(2)
        if self.fail is not None:
            failure, self.fail = self.fail, None
            raise failure
        stream.append(audio)
        return self.decodes is None or len(stream) in self.decodes

    def words(self, stream):
        self.read_at.append(len(stream))
        if self.script is None or not stream:
            return ""
        return self.script[min(len(stream), len(self.script)) - 1]

    def finish(self, stream):
        self.finished.append(stream)
        heard = self.heard.pop(0) if isinstance(self.heard, list) else self.heard
        if isinstance(heard, Exception):
            raise heard
        return heard


def test_nemotron_hears_the_recording_as_its_made():
    nemotron = FakeNemotron()
    stt = speech_to_text.NemotronSpeechToText(nemotron)
    transcription = stt.listen()
    pieces = _pieces(0.1, 0.2, 0.3)
    for piece in pieces:
        transcription.add(piece)

    assert transcription.finish(np.concatenate(pieces))["text"] == "Set a timer for ten minutes."
    # In order, through the one stream - and not all over again once it was over.
    assert len(nemotron.streams) == 1
    assert np.array_equal(np.concatenate(nemotron.streams[0]), np.concatenate(pieces))
    assert stt.loaded


def test_the_recording_never_waits_for_nemotron():
    import threading

    nemotron = FakeNemotron()
    nemotron.busy = threading.Event()
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    transcription.add(_pieces(0.1)[0])
    transcription.add(_pieces(0.2)[0])

    # Nemotron is still busy with the first piece, and yet the recording has carried on.
    assert all(stream == [] for stream in nemotron.streams)
    nemotron.busy.set()
    assert transcription.finish(np.concatenate(_pieces(0.1, 0.2)))["text"] == "Set a timer for ten minutes."
    assert len(nemotron.streams[0]) == 2


def test_if_nemotron_fails_while_listening_the_whole_recording_is_heard_again():
    nemotron = FakeNemotron()
    nemotron.fail = RuntimeError("Failed to decode")
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    pieces = _pieces(0.1, 0.2)
    for piece in pieces:
        transcription.add(piece)

    assert transcription.finish(np.concatenate(pieces))["text"] == "Set a timer for ten minutes."
    # Afresh, through a stream of its own, so nothing said is lost.
    assert np.array_equal(np.concatenate(nemotron.finished[-1]), np.concatenate(pieces))


def test_a_recording_which_came_to_nothing_isnt_finished():
    # Finishing costs Nemotron the second of quiet it's given after every recording.
    nemotron = FakeNemotron()
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    transcription.add(_pieces(0.1)[0])
    transcription.cancel()
    assert nemotron.finished == []


def test_nemotron_imagining_thank_you_is_thrown_away():
    transcription = speech_to_text.NemotronSpeechToText(FakeNemotron(heard="Thank you.")).listen()
    transcription.add(_pieces(0.1)[0])
    assert transcription.finish(_pieces(0.1)[0])["text"] == ""


def test_a_nemotron_which_hangs_is_given_up_on(monkeypatch):
    # The session waited for it for good - stuck, with its satellite still connected,
    # so every wake word there got silence.
    import threading
    import time

    monkeypatch.setattr(speech_to_text, "FINISH_LIMIT", 0.1)
    monkeypatch.setattr(speech_to_text, "CANCEL_LIMIT", 0.1)
    nemotron = FakeNemotron()
    nemotron.busy = threading.Event()
    stt = speech_to_text.NemotronSpeechToText(nemotron)
    try:
        finishing = stt.listen()
        finishing.add(_pieces(0.1)[0])
        with pytest.raises(TimeoutError):
            finishing.finish(_pieces(0.1)[0])

        cancelling = stt.listen()
        cancelling.add(_pieces(0.1)[0])
        started = time.monotonic()
        cancelling.cancel()
        assert time.monotonic() - started < 1
    finally:
        nemotron.busy.set()


class _Hanging(FakeNemotron):
    """A Nemotron which hangs on each piece it's given while hanging is set - until the test lets it go."""

    def __init__(self):
        import threading

        super().__init__()
        self.hanging = True
        self.let_go = threading.Event()

    def add(self, stream, audio):
        if self.hanging:
            self.let_go.wait(10)
        return super().add(stream, audio)


def _given_up_on(stt):
    """One recording, which the Nemotron given never finishes in time."""
    transcription = stt.listen()
    transcription.add(_pieces(0.1)[0])
    with pytest.raises(TimeoutError):
        transcription.finish(_pieces(0.1)[0])


def test_a_nemotron_given_up_on_in_a_row_and_never_finishing_has_hung(monkeypatch):
    # Every request was apologised for after FINISH_LIMIT, for good, and nothing
    # restarted the brain to load it again - see Session._moved.
    import time

    monkeypatch.setattr(speech_to_text, "FINISH_LIMIT", 0.1)
    nemotron = _Hanging()
    stt = speech_to_text.NemotronSpeechToText(nemotron)
    try:
        for _ in range(speech_to_text.GIVE_UPS):
            assert not stt.hung
            _given_up_on(stt)
        assert stt.hung
    finally:
        nemotron.let_go.set()
    # A machine merely slow finishes them in the end, so it hasn't.
    for _ in range(400):
        if not stt.hung:
            break
        time.sleep(0.005)
    assert not stt.hung


def test_a_recording_heard_in_time_means_nemotron_hasnt_hung(monkeypatch):
    monkeypatch.setattr(speech_to_text, "FINISH_LIMIT", 0.1)
    nemotron = _Hanging()
    stt = speech_to_text.NemotronSpeechToText(nemotron)
    try:
        for _ in range(speech_to_text.GIVE_UPS - 1):
            _given_up_on(stt)
        nemotron.hanging = False
        transcription = stt.listen()
        transcription.add(_pieces(0.1)[0])
        assert transcription.finish(_pieces(0.1)[0])["text"] == "Set a timer for ten minutes."
        nemotron.hanging = True
        # Not in a row, then.
        _given_up_on(stt)
        assert not stt.hung
    finally:
        nemotron.let_go.set()


# How long the words have been still, which a push-to-talk recording ends on.

def _tenths(count):
    """Pieces of a recording, each 0.1s of quiet - 1600 samples at 16kHz."""
    return [np.zeros(1600, dtype=np.float32) for _ in range(count)]


def _heard_pieces(nemotron, count):
    """
    A recording of count pieces, each 0.1s, given to a Nemotron and all taken by it.

    Returns:
        The transcription, cancelled so that its thread has been through every piece.
    """
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    for piece in _tenths(count):
        transcription.add(piece)
    transcription.cancel()
    return transcription


@pytest.mark.parametrize("script", [None, ["", "", ""], ["You"], ["", "Thank you."]])
def test_quiet_words_is_none_until_a_word(script):
    # Nothing heard yet, and words Nemotron imagines in noise, aren't a word to wait on
    # the end of.
    nemotron = FakeNemotron()
    nemotron.script = script
    assert _heard_pieces(nemotron, 5).quiet_words() is None


def test_quiet_words_counts_audio_since_the_words_last_changed():
    nemotron = FakeNemotron()
    # The words change at the third piece and then stay as they are.
    nemotron.script = ["", "", "Set"]
    quiet = _heard_pieces(nemotron, 8).quiet_words()
    assert quiet == pytest.approx(0.5, abs=0.01)


def test_quiet_words_starts_again_when_the_words_change():
    nemotron = FakeNemotron()
    nemotron.script = ["", "", "Set", "Set a", "Set a", "Set a"]
    # Changed last at the fourth piece, of eight.
    assert _heard_pieces(nemotron, 8).quiet_words() == pytest.approx(0.4, abs=0.01)


def test_quiet_words_is_nothing_while_the_words_are_still_changing():
    nemotron = FakeNemotron()
    nemotron.script = ["Set", "Set a", "Set a timer"]
    assert _heard_pieces(nemotron, 3).quiet_words() == pytest.approx(0.0, abs=0.01)


def test_a_word_heard_stays_heard_when_the_words_later_come_to_nothing_but_noise():
    # Nemotron's words-so-far can be revised: a real word was still heard in this
    # recording.
    nemotron = FakeNemotron()
    nemotron.script = ["Set", "You"]
    assert _heard_pieces(nemotron, 5).quiet_words() == pytest.approx(0.3, abs=0.01)


@pytest.mark.parametrize("script", [["Thank", "Thank you."], ["Thanks for"], ["Thank you for"], ["Bye", "Bye bye."],
                                    [".", "..."]])
def test_the_start_of_words_imagined_in_noise_isnt_a_word_yet(script):
    # Nemotron's words come a word at a time, so "Thank" is how "Thank you." starts; nor is
    # punctuation on its own a word.
    nemotron = FakeNemotron()
    nemotron.script = script
    assert _heard_pieces(nemotron, 5).quiet_words() is None


@pytest.mark.parametrize("first", ["Set", "By", "Thanks, set", "You know", "5"])
def test_words_which_start_nothing_imagined_are_real_at_once(first):
    nemotron = FakeNemotron()
    nemotron.script = [first, first + " a"]
    assert _heard_pieces(nemotron, 1).quiet_words() == pytest.approx(0.0, abs=0.01)


def test_the_words_are_only_read_once_nemotron_has_worked_on_more_of_the_recording():
    # It works through the recording a chunk at a time, about 0.56s, so its words can't have
    # changed after a piece it only kept - and every satellite's recording is heard this way.
    nemotron = FakeNemotron()
    nemotron.script = ["", "", "", "Set", "Set", "Set", "Set a"]
    nemotron.decodes = {4, 7}
    transcription = _heard_pieces(nemotron, 8)

    assert nemotron.read_at == [4, 7]
    # The audio is still counted a piece at a time: the words changed at the 7th piece of 8.
    assert transcription.quiet_words() == pytest.approx(0.1, abs=0.01)


def test_nemotron_says_whether_it_worked_on_what_it_was_given():
    from voice_assistant.nemotron import Nemotron

    class Recognizer:
        """Stands in for sherpa-onnx's: ready to work on the stream as many times as the test says."""

        def __init__(self):
            self.ready = 0
            self.decoded = 0

        def is_ready(self, stream):
            return self.ready > 0

        def decode_stream(self, stream):
            self.ready -= 1
            self.decoded += 1

    # Made without its model, which needs sherpa-onnx.
    nemotron = Nemotron.__new__(Nemotron)
    nemotron.recognizer = Recognizer()
    stream = SimpleNamespace(accept_waveform=lambda rate, audio: None)

    assert nemotron.add(stream, np.zeros(480, dtype=np.float32)) is False
    nemotron.recognizer.ready = 2
    assert nemotron.add(stream, np.zeros(480, dtype=np.float32)) is True
    assert nemotron.recognizer.decoded == 2


def _wait_for(condition, seconds=2.0):
    import time

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.005)
    return condition()


def test_quiet_words_counts_audio_not_clock_time():
    import threading
    import time

    nemotron = FakeNemotron()
    nemotron.script = ["Set"]
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    try:
        first, *later = _tenths(3)
        transcription.add(first)
        assert _wait_for(lambda: transcription.quiet_words() is not None)
        assert transcription.quiet_words() == pytest.approx(0.0, abs=0.01)

        # Nemotron falls behind: the next pieces are in its queue, none of them taken.
        nemotron.busy = threading.Event()
        for piece in later:
            transcription.add(piece)
        time.sleep(0.3)
        assert transcription.quiet_words() == pytest.approx(0.0, abs=0.01)

        # And as it takes them, each one is 0.1s.
        nemotron.busy.set()
        assert _wait_for(lambda: transcription.quiet_words() == pytest.approx(0.2, abs=0.01))
    finally:
        nemotron.busy = None
        transcription.cancel()


class _WithoutWords(FakeNemotron):
    """A Nemotron which can't say what it has heard so far."""

    def __init__(self):
        super().__init__()
        self.asked = 0

    def words(self, stream):
        self.asked += 1
        raise RuntimeError("no words so far")


def test_a_nemotron_without_words_leaves_quiet_words_none(caplog):
    nemotron = _WithoutWords()
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    pieces = _tenths(5)
    for piece in pieces:
        transcription.add(piece)

    with caplog.at_level("WARNING"):
        heard = transcription.finish(np.concatenate(pieces))

    assert transcription.quiet_words() is None
    # The recording is heard as it was, the words at the end the same.
    assert heard["text"] == "Set a timer for ten minutes."
    assert len(nemotron.streams[0]) == 5
    assert nemotron.finished == [nemotron.streams[0]]
    # Said once, not after every piece.
    assert len([record for record in caplog.records if "no words so far" in record.getMessage()]) == 1
    # And not asked again after the first failure.
    assert nemotron.asked == 1


class _WordsThenFail(FakeNemotron):
    """A Nemotron which says its words for the first pieces, then can't."""

    def __init__(self, working):
        super().__init__()
        self.working = working
        self.script = ["Set"]

    def words(self, stream):
        if len(stream) > self.working:
            raise RuntimeError("no words so far")
        return super().words(stream)


def test_quiet_words_goes_back_to_none_once_nemotron_cant_say_its_words(caplog):
    # A recording can't end on its words being still when they're no longer known:
    # the audio carries on being given, but that isn't the words standing still.
    nemotron = _WordsThenFail(working=2)
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    for piece in _tenths(3):
        transcription.add(piece)
    assert _wait_for(lambda: len(nemotron.streams[0]) == 3)
    for piece in _tenths(17):
        transcription.add(piece)
    transcription.cancel()
    assert len(nemotron.streams[0]) == 20
    assert transcription.quiet_words() is None


class _OddWords(FakeNemotron):
    """A Nemotron whose words aren't text, so reading what they are goes wrong here and not there."""

    def words(self, stream):
        return 5


def test_words_which_cant_be_read_never_send_the_recording_to_be_heard_again(caplog):
    nemotron = _OddWords()
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    pieces = _tenths(4)
    for piece in pieces:
        transcription.add(piece)

    with caplog.at_level("WARNING"):
        heard = transcription.finish(np.concatenate(pieces))

    assert transcription.quiet_words() is None
    assert heard["text"] == "Set a timer for ten minutes."
    # Heard as it was made, through the one stream, rather than again from the start.
    assert len(nemotron.streams) == 1 and len(nemotron.finished) == 1
    assert not [record for record in caplog.records if "starting again" in record.getMessage()]


# A lone short word - "Pause.", "Wait.", "Play." - which Nemotron so often hears as nothing.

def _heard_after_nothing(*heard, please=None, timeline=None, quiet_after=0.0, first="", wake_word=None):
    """
    Nemotron hearing nothing in a recording of the user talking - or first, such as
    only the wake word - then each of heard in turn as it listens again.

    Returns:
        What finish gave, and the Nemotron, whose streams are what it was given.
    """
    nemotron = FakeNemotron(heard=[first, *heard])
    transcription = speech_to_text.NemotronSpeechToText(nemotron, please=please).listen()
    pieces = _pieces(0.1, 0.2)
    for piece in pieces:
        transcription.add(piece)
    return transcription.finish(np.concatenate(pieces), timeline=timeline, quiet_after=quiet_after,
                                wake_word=wake_word), nemotron


def test_a_lone_word_heard_as_nothing_is_heard_again_said_twice(caplog):
    caplog.set_level("INFO")
    speech = np.concatenate(_pieces(0.1, 0.2))
    result, nemotron = _heard_after_nothing("pause pause", quiet_after=0.03)

    assert result["text"] == "pause"
    # The words without the quiet the recording stopped after, a moment of quiet,
    # then the words again - through a stream of its own.
    again = np.concatenate(nemotron.streams[1])
    words = speech[:480]
    assert np.array_equal(again, np.concatenate([words, np.zeros(round(0.3 * 16000)), words]))
    assert "Heard nothing, so listening again with it said twice: 'pause'" in caplog.text


@pytest.mark.parametrize("heard, meant", [
    ("Pause. Pause.", "Pause."),
    ("Turn it up, turn it up.", "Turn it up"),
    ("louder", ""),
    ("cause pause", ""),
    ("play play play", ""),
    # Run together, as one word.
    ("Pause-pause.", "pause"),
])
def test_only_the_same_words_twice_are_kept(heard, meant):
    assert speech_to_text._said_twice(heard) == meant


def test_halves_which_differ_are_heard_again_after_please():
    please = np.full(800, 0.5, dtype=np.float32)
    result, nemotron = _heard_after_nothing("cause pause", "please pause", please=please)

    assert result["text"] == "pause"
    speech = np.concatenate(_pieces(0.1, 0.2))
    assert np.array_equal(np.concatenate(nemotron.streams[2]),
                          np.concatenate([please, np.zeros(round(0.3 * 16000)), speech]))


@pytest.mark.parametrize("heard", ["", "pause", "Please.", "Thank you, please.", "Please, please."])
def test_please_must_come_first_and_be_followed_by_something(heard):
    please = np.full(800, 0.5, dtype=np.float32)
    assert _heard_after_nothing("x y", heard, please=please)[0]["text"] == ""


def test_nothing_heard_three_times_is_nothing():
    please = np.full(800, 0.5, dtype=np.float32)
    result, nemotron = _heard_after_nothing("x y", "", please=please)

    assert result["text"] == ""
    assert len(nemotron.streams) == 3


def test_without_please_its_heard_again_only_said_twice():
    # Piper couldn't say "Please" as the brain started.
    result, nemotron = _heard_after_nothing("x y")
    assert result["text"] == "" and len(nemotron.streams) == 2


def test_hearing_again_is_timed_on_its_own():
    from voice_assistant.timeline import Timeline

    timeline = Timeline()
    _heard_after_nothing("pause pause", timeline=timeline)
    assert {"stt_retry_started", "stt_retry_done"} <= set(timeline.marks)
    assert timeline.notes["heard_again"] == "twice"


def test_words_heard_the_first_time_arent_heard_again():
    # Listening again takes a second or so, which a request heard first time never waits for.
    from voice_assistant.timeline import Timeline

    nemotron = FakeNemotron(heard=["Pause the music.", "never asked for"])
    timeline = Timeline()
    transcription = speech_to_text.NemotronSpeechToText(nemotron, please=np.ones(800, np.float32)).listen()
    transcription.add(_pieces(0.1)[0])

    assert transcription.finish(_pieces(0.1)[0], timeline=timeline)["text"] == "Pause the music."
    assert len(nemotron.streams) == 1 and timeline.marks == {}


def test_a_recording_with_no_speech_found_in_it_isnt_heard_again():
    # Nothing is handed over until the recording finds the user talking, so a
    # transcription given nothing had none in it.
    nemotron = FakeNemotron(heard=["", "pause pause"])
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()

    assert transcription.finish(np.zeros(0, np.float32))["text"] == ""
    assert len(nemotron.streams) == 1


@pytest.mark.parametrize("seconds, heard_again", [(3.0, True), (3.1, False), (14.5, False)])
def test_only_a_short_recording_is_heard_again(seconds, heard_again):
    # Hearing again decodes the recording about three times over - for a long one, a tap
    # running or a hoover that sounded like talking, a long wait before the sorry, and
    # Nemotron still busy after FINISH_LIMIT. Timed without the quiet it stopped after.
    nemotron = FakeNemotron(heard=["", "pause pause"])
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    recording = np.full(round((seconds + 0.6) * 16000), 0.1, dtype=np.float32)
    transcription.add(recording)

    result = transcription.finish(recording, quiet_after=0.6)
    assert result["text"] == ("pause" if heard_again else "")
    assert len(nemotron.streams) == (2 if heard_again else 1)


def test_a_nemotron_which_fails_listening_again_hears_nothing(caplog):
    nemotron = FakeNemotron(heard=["", RuntimeError("Failed to decode")])
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    transcription.add(_pieces(0.1)[0])

    assert transcription.finish(_pieces(0.1)[0])["text"] == ""
    assert "Failed to decode" in caplog.text


class FakePiper:
    """Stands in for Piper, saying each thing as the test sets, at 22050Hz."""

    sample_rate = 22050

    def __init__(self, pieces):
        self.pieces = pieces
        self.said = []

    def stream(self, text, remember=True):
        self.said.append((text, remember))
        if isinstance(self.pieces, Exception):
            raise self.pieces
        yield from self.pieces


def test_please_is_said_once_by_piper_at_16khz_without_its_quiet():
    pytest.importorskip("soxr")
    word = np.sin(np.arange(11025) / 5).astype(np.float32) * 0.5
    piper = FakePiper([np.zeros(2205, np.float32), word, np.zeros(4410, np.float32)])

    please = speech_to_text.make_please(piper)
    assert piper.said == [("Please", False)]
    assert please.dtype == np.float32
    # Half a second of it, give or take the edges of the quiet trimmed.
    assert abs(len(please) - 8000) < 400


@pytest.mark.parametrize("pieces", [[], [np.zeros(2205, np.float32)], OSError("No Piper")])
def test_please_is_done_without_if_piper_cant_say_it(pieces):
    pytest.importorskip("soxr")
    assert speech_to_text.make_please(FakePiper(pieces)) is None


def test_words_imagined_in_noise_arent_heard_again():
    # Most likely a false wake word - a cough heard as "Thank you." - so it isn't
    # worth a second or two more, nor an apology.
    nemotron = FakeNemotron(heard=["Thank you.", "pause pause"])
    transcription = speech_to_text.NemotronSpeechToText(nemotron, please=np.ones(800, np.float32)).listen()
    transcription.add(_pieces(0.1)[0])

    result = transcription.finish(_pieces(0.1)[0])
    assert result["text"] == "" and result["imagined"]
    assert len(nemotron.streams) == 1


def test_nothing_heard_at_all_is_heard_again_and_not_taken_for_noise():
    # Even if hearing it again only imagines words, the user did say something.
    result, nemotron = _heard_after_nothing("Thank you. Thank you.")
    assert result["text"] == "" and not result["imagined"]
    assert len(nemotron.streams) == 2

    result, nemotron = _heard_after_nothing("pause pause")
    assert result["text"] == "pause" and not result["imagined"]


# Only the wake word - all Nemotron sometimes hears of "Nova, pause."

def test_only_the_wake_word_is_heard_again_and_the_wake_word_left_out():
    result, nemotron = _heard_after_nothing("Nova, pause. Nova, pause.", first="Nova.", wake_word="Hey Nova")
    assert result["text"] == "Pause." and not result["imagined"]
    assert len(nemotron.streams) == 2


def test_only_the_wake_word_heard_again_and_again_is_nothing():
    please = np.full(800, 0.5, dtype=np.float32)
    timeline = __import__("voice_assistant.timeline", fromlist=["Timeline"]).Timeline()
    result, nemotron = _heard_after_nothing("Nova. Nova.", "Please, Nova.", please=please, first="Hey, Nova.",
                                            wake_word="Hey Nova", timeline=timeline)
    assert result["text"] == "" and not result["imagined"]
    assert len(nemotron.streams) == 3 and timeline.notes["heard_again"] == "nothing"


def test_the_wake_word_with_a_request_isnt_heard_again():
    nemotron = FakeNemotron(heard=["Nova, pause.", "never asked for"])
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    transcription.add(_pieces(0.1)[0])
    assert transcription.finish(_pieces(0.1)[0], wake_word="Hey Nova")["text"] == "Nova, pause."
    assert len(nemotron.streams) == 1


def test_with_no_wake_word_said_first_a_word_before_nova_is_never_taken_for_it():
    # A turn of a conversation, an answer or a press: "Goodbye, Nova." was blanked as the wake word's end
    # misheard, then heard again, and each hearing blanked the same way.
    nemotron = FakeNemotron(heard=["Goodbye, Nova.", "never asked for"])
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    transcription.add(_pieces(0.1)[0])
    heard = transcription.finish(_pieces(0.1)[0], wake_word="Hey Nova", misheard=False)
    assert heard["text"] == "Goodbye, Nova." and len(nemotron.streams) == 1


def test_with_no_wake_word_said_first_the_second_models_word_before_nova_is_kept():
    nemotron = FakeNemotron(heard=["", "never asked for"])
    transcription = speech_to_text.NemotronSpeechToText(nemotron, fallback=FakeParakeet("Stop, Nova.")).listen()
    transcription.add(_pieces(0.1)[0])
    heard = transcription.finish(_pieces(0.1)[0], wake_word="Hey Nova", misheard=False)
    assert heard["text"] == "Stop, Nova." and len(nemotron.streams) == 1


def test_with_no_wake_word_said_first_a_word_before_nova_heard_again_is_kept():
    nemotron = FakeNemotron(heard=["", "Stop, Nova. Stop, Nova."])
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    transcription.add(_pieces(0.1)[0])
    heard = transcription.finish(_pieces(0.1)[0], wake_word="Hey Nova", misheard=False)
    assert heard["text"] == "Stop, Nova." and len(nemotron.streams) == 2


def test_a_nemotron_which_hangs_listening_again_is_given_up_on(monkeypatch):
    import threading

    monkeypatch.setattr(speech_to_text, "FINISH_LIMIT", 0.1)
    stuck = threading.Event()

    class Hanging(FakeNemotron):
        def finish(self, stream):
            if self.finished:
                stuck.wait(2)
            return super().finish(stream)

    nemotron = Hanging(heard=["", "pause pause"])
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    transcription.add(_pieces(0.1)[0])
    try:
        with pytest.raises(TimeoutError):
            transcription.finish(_pieces(0.1)[0])
    finally:
        stuck.set()


# The second model, Parakeet - asked first when Nemotron hears nothing in the user talking.

class FakeParakeet:
    """Stands in for Parakeet, hearing what the test sets - or raising it, if it's an exception."""

    def __init__(self, heard):
        self.heard = heard
        self.given = []

    def transcribe(self, audio):
        self.given.append(audio)
        if isinstance(self.heard, Exception):
            raise self.heard
        return self.heard


def _fallback_after_nothing(fallback, *heard, first="", wake_word=None, timeline=None):
    """
    Nemotron hearing first in a recording of the user talking, with the fallback set -
    then each of heard in turn, if it's heard again.

    Returns:
        What finish gave, and the Nemotron.
    """
    nemotron = FakeNemotron(heard=[first, *heard])
    transcription = speech_to_text.NemotronSpeechToText(nemotron, fallback=fallback).listen()
    pieces = _pieces(0.1, 0.2)
    for piece in pieces:
        transcription.add(piece)
    return transcription.finish(np.concatenate(pieces), timeline=timeline, quiet_after=0.03,
                                wake_word=wake_word), nemotron


def test_nothing_heard_is_asked_of_the_second_model_first(caplog):
    from voice_assistant.timeline import Timeline

    caplog.set_level("INFO")
    fallback = FakeParakeet("Pause.")
    timeline = Timeline()
    result, nemotron = _fallback_after_nothing(fallback, "never asked for", timeline=timeline)

    assert result["text"] == "Pause." and not result["imagined"]
    # Given the words without the quiet the recording stopped after, as hearing again is -
    # and Nemotron never asked again.
    assert np.array_equal(fallback.given[0], np.concatenate(_pieces(0.1, 0.2))[:480])
    assert len(nemotron.streams) == 1
    assert "Heard nothing, so asked the second model: 'Pause.'" in caplog.text
    assert {"stt_fallback_started", "stt_fallback_done", "stt_retry_started", "stt_retry_done"} <= set(timeline.marks)
    assert timeline.notes["heard_again"] == "fallback"


@pytest.mark.parametrize("fallback", ["", "Thank you.", "Nova.", RuntimeError("Failed to decode")])
def test_nothing_from_the_second_model_is_heard_again_as_before(fallback, caplog):
    # A word it imagines in noise, or only the wake word, is nothing from it too.
    from voice_assistant.timeline import Timeline

    timeline = Timeline()
    result, nemotron = _fallback_after_nothing(FakeParakeet(fallback), "pause pause", wake_word="Hey Nova",
                                               timeline=timeline)
    assert result["text"] == "Pause"
    assert len(nemotron.streams) == 2 and timeline.notes["heard_again"] == "twice"
    if isinstance(fallback, Exception):
        assert "Failed to decode" in caplog.text


def test_without_a_second_model_its_heard_again_as_before():
    from voice_assistant.timeline import Timeline

    timeline = Timeline()
    result, nemotron = _fallback_after_nothing(None, "pause pause", timeline=timeline)
    assert result["text"] == "pause" and len(nemotron.streams) == 2
    assert set(timeline.marks) == {"stt_retry_started", "stt_retry_done"}


# Between a conversation's turns, where a sound heard as nothing is most often a cough or a door

def _noise_between_turns(nemotron, fallback, timeline=None):
    please = np.full(800, 0.5, dtype=np.float32)
    transcription = speech_to_text.NemotronSpeechToText(nemotron, please=please, fallback=fallback).listen()
    transcription.add(_pieces(0.1)[0])
    return transcription.finish(_pieces(0.1)[0], timeline=timeline, hear_again=False)


def test_between_a_conversations_turns_nothing_from_the_second_model_isnt_heard_again():
    # Said twice and then after "Please" took Nemotron 2.5 to 4.4 seconds on the brain, in which the
    # conversation heard nothing - and five times in eight found nothing either.
    from voice_assistant.timeline import Timeline

    timeline = Timeline()
    nemotron, fallback = FakeNemotron(heard=["", "never asked for"]), FakeParakeet("")
    result = _noise_between_turns(nemotron, fallback, timeline)
    assert result["text"] == "" and not result["imagined"]
    assert len(fallback.given) == 1 and len(nemotron.streams) == 1
    assert timeline.notes["heard_again"] == "nothing"


def test_between_a_conversations_turns_a_lone_word_the_second_model_hears_is_still_found():
    # "Stop." or "Pause.", which Nemotron loses and the second model finds in a tenth of a second.
    nemotron = FakeNemotron(heard=["", "never asked for"])
    assert _noise_between_turns(nemotron, FakeParakeet("Stop."))["text"] == "Stop."
    assert len(nemotron.streams) == 1


def test_between_a_conversations_turns_its_heard_again_all_the_same_without_a_second_model():
    # Switched off or not loaded, nothing else would find the lone word.
    nemotron = FakeNemotron(heard=["", "stop stop"])
    assert _noise_between_turns(nemotron, None)["text"] == "stop"
    assert len(nemotron.streams) == 2


def test_the_second_models_words_lose_the_wake_word():
    result, nemotron = _fallback_after_nothing(FakeParakeet("Nova, pause."), first="Nova.", wake_word="Hey Nova")
    assert result["text"] == "Pause."
    assert len(nemotron.streams) == 1


def test_the_wake_word_run_into_a_word_by_the_second_model_is_kept_too():
    # "Novopause." is the intents' to take as the wake word run into "pause".
    result, nemotron = _fallback_after_nothing(FakeParakeet("Novopause."), first="Nova.", wake_word="Hey Nova")
    assert result["text"] == "Novopause."
    assert len(nemotron.streams) == 1


@pytest.mark.parametrize("first", ["Nova.", "Hey, Nova.", "Novo.", "Um, Nova."])
def test_only_the_wake_word_with_other_words_from_the_second_model_is_heard_again(first, caplog):
    # 30 Nov: speech found as the wake word was still being said, Nemotron's "Nova" and Parakeet's
    # "Norfolk", which went to Claude. Heard again it's only the wake word, so nothing.
    from voice_assistant.timeline import Timeline

    caplog.set_level("INFO")
    timeline = Timeline()
    result, nemotron = _fallback_after_nothing(FakeParakeet("Norfolk."), "Nova. Nova.", first=first,
                                               wake_word="Hey Nova", timeline=timeline)
    assert result["text"] == "" and not result["imagined"]
    assert len(nemotron.streams) == 2 and timeline.notes["heard_again"] == "nothing"
    assert "Nemotron heard only the wake word, and this hasn't it in front" in caplog.text


def test_nova_pause_heard_as_the_wake_word_is_still_found_by_hearing_it_again():
    # The second model has never put the wake word in front live, so "Nova, pause." heard by Nemotron as
    # "Nova." is only rescued by hearing it again, as daf6e83 had it.
    result, nemotron = _fallback_after_nothing(FakeParakeet("Pause."), "Nova, pause. Nova, pause.", first="Nova.",
                                               wake_word="Hey Nova")
    assert result["text"] == "Pause."
    assert len(nemotron.streams) == 2


def test_only_the_wake_word_misheard_without_a_second_model_is_heard_again():
    # "Novo." was a request for Claude before.
    result, nemotron = _heard_after_nothing("Nova, pause. Nova, pause.", first="Novo.", wake_word="Hey Nova")
    assert result["text"] == "Pause."
    assert len(nemotron.streams) == 2


def test_only_the_wake_word_misheard_and_not_heard_again_is_never_a_request():
    fallback = FakeParakeet("never asked for")
    nemotron = FakeNemotron(heard=["Novo."])
    transcription = speech_to_text.NemotronSpeechToText(nemotron, fallback=fallback).listen()
    recording = np.full(round(3.6 * 16000), 0.1, dtype=np.float32)
    transcription.add(recording)

    assert transcription.finish(recording, quiet_after=0.5, wake_word="Hey Nova")["text"] == ""
    assert fallback.given == []


@pytest.mark.parametrize("fallback", ["Noble.", "Novo.", "Um, Nova.", "Hey, Novo, er.", "over"])
def test_the_wake_word_misheard_or_with_filler_from_the_second_model_is_nothing_from_it(fallback):
    # 30 Nov: Nemotron heard nothing and Parakeet "Noble was fine." - its "Noble" is the wake word.
    result, nemotron = _fallback_after_nothing(FakeParakeet(fallback), "pause pause", wake_word="Hey Nova")
    assert result["text"] == "Pause"
    assert len(nemotron.streams) == 2


@pytest.mark.parametrize("fallback", ["Noble was fine.", "No.", "Now.", "November."])
def test_more_than_the_wake_word_from_the_second_model_is_still_heard(fallback):
    # Not guessed at: words besides the wake word may be the request, and a lone "No." is an answer.
    result, nemotron = _fallback_after_nothing(FakeParakeet(fallback), "never asked for", wake_word="Hey Nova")
    assert result["text"] == fallback
    assert len(nemotron.streams) == 1


def test_words_heard_the_first_time_are_never_asked_of_the_second_model():
    fallback = FakeParakeet("never asked for")
    nemotron = FakeNemotron(heard=["Pause the music."])
    transcription = speech_to_text.NemotronSpeechToText(nemotron, fallback=fallback).listen()
    transcription.add(_pieces(0.1)[0])

    assert transcription.finish(_pieces(0.1)[0])["text"] == "Pause the music."
    assert fallback.given == []


def test_a_long_recording_isnt_asked_of_the_second_model_either():
    fallback = FakeParakeet("never asked for")
    nemotron = FakeNemotron(heard=[""])
    transcription = speech_to_text.NemotronSpeechToText(nemotron, fallback=fallback).listen()
    recording = np.full(round(3.6 * 16000), 0.1, dtype=np.float32)
    transcription.add(recording)

    assert transcription.finish(recording, quiet_after=0.5)["text"] == ""
    assert fallback.given == []


class FakeSherpa:
    """Stands in for sherpa-onnx's offline recogniser, hearing "Pause." in whatever it's given."""

    def __init__(self):
        self.made = None
        self.given = []

    def from_transducer(self, **settings):
        self.made = settings
        return self

    def create_stream(self):
        return SimpleNamespace(accept_waveform=lambda rate, audio: self.given.append((rate, audio)),
                               result=SimpleNamespace(text=" Pause. "))

    def decode_stream(self, stream):
        pass


def _model_folder(tmp_path):
    for name in ("tokens.txt", "encoder.int8.onnx", "decoder.int8.onnx", "joiner.int8.onnx"):
        (tmp_path / name).write_text("")
    return str(tmp_path)


def test_parakeet_hears_a_whole_recording(tmp_path, monkeypatch):
    from voice_assistant import parakeet

    sherpa = FakeSherpa()
    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace(OfflineRecognizer=sherpa))
    model = parakeet.Parakeet(_model_folder(tmp_path))

    assert sherpa.made["model_type"] == "nemo_transducer"
    assert sherpa.made["encoder"] == f"{tmp_path}/encoder.int8.onnx"
    audio = np.full(800, 0.1, dtype=np.float32)
    assert model.transcribe(audio) == "Pause."
    assert sherpa.given[0][0] == 16000 and np.array_equal(sherpa.given[0][1], audio)


def test_parakeet_without_its_model_says_so_before_sherpa_onnx_sees_it(tmp_path, monkeypatch):
    # sherpa-onnx can stop the whole process over a missing file, rather than raise.
    from voice_assistant import parakeet

    sherpa = FakeSherpa()
    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace(OfflineRecognizer=sherpa))
    with pytest.raises(FileNotFoundError, match="tokens.txt"):
        parakeet.Parakeet(str(tmp_path / "missing"))
    assert sherpa.made is None


def test_nemotron_without_its_model_says_so_before_sherpa_onnx_sees_it(tmp_path, monkeypatch):
    # As Parakeet does - and Nova can't hear at all without this one, so the brain doesn't start.
    from voice_assistant import nemotron, paths

    given = []
    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace(
        OnlineRecognizer=SimpleNamespace(from_transducer=lambda **kwargs: given.append(kwargs))))
    # Half unpacked: the tokens, and nothing else.
    (tmp_path / "tokens.txt").write_text("")
    with pytest.raises(paths.NotInstalled, match="encoder.int8.onnx isn't there"):
        nemotron.Nemotron(str(tmp_path))
    assert given == []


class StuckSherpa(FakeSherpa):
    """FakeSherpa, each decode held until the test lets it go - noting when each starts and ends."""

    def __init__(self):
        super().__init__()
        import threading

        self.going = threading.Event()
        self.decoding = threading.Event()
        self.happened = []

    def decode_stream(self, stream):
        self.happened.append("started")
        self.decoding.set()
        self.going.wait(5)
        self.happened.append("ended")


def _stuck_parakeet(tmp_path, monkeypatch):
    """A real Parakeet over StuckSherpa, and the StuckSherpa."""
    from voice_assistant import parakeet

    sherpa = StuckSherpa()
    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace(OfflineRecognizer=sherpa))
    return parakeet.Parakeet(_model_folder(tmp_path)), sherpa


def test_parakeet_decodes_take_turns(tmp_path, monkeypatch):
    import threading

    model, sherpa = _stuck_parakeet(tmp_path, monkeypatch)
    audio = np.zeros(800, dtype=np.float32)
    first = threading.Thread(target=model.transcribe, args=(audio,))
    second = threading.Thread(target=model.transcribe, args=(audio,))
    first.start()
    assert sherpa.decoding.wait(2)
    second.start()
    second.join(0.2)
    # The second waits for the first, rather than decoding alongside it.
    assert sherpa.happened == ["started"]
    sherpa.going.set()
    first.join(2)
    second.join(2)
    assert sherpa.happened == ["started", "ended", "started", "ended"]


def test_a_parakeet_which_hangs_never_holds_up_hearing_again(tmp_path, monkeypatch, caplog):
    # One decode stuck for good keeps its turn - the next lone word goes straight on to
    # hearing again, rather than waiting out FINISH_LIMIT behind it.
    import threading
    import time
    from voice_assistant import parakeet

    monkeypatch.setattr(parakeet, "TURN_LIMIT", 0.1)
    model, sherpa = _stuck_parakeet(tmp_path, monkeypatch)
    stuck = threading.Thread(target=model.transcribe, args=(np.zeros(800, dtype=np.float32),), daemon=True)
    stuck.start()
    try:
        assert sherpa.decoding.wait(2)
        started = time.monotonic()
        result, nemotron = _fallback_after_nothing(model, "pause pause")
        assert result["text"] == "pause" and len(nemotron.streams) == 2
        assert time.monotonic() - started < 2
        warnings = [record.message for record in caplog.records if record.levelname == "WARNING"]
        assert len(warnings) == 1 and "second speech model" in warnings[0]
    finally:
        sherpa.going.set()
        stuck.join(2)


def test_a_request_given_up_on_isnt_timed_afterwards(monkeypatch):
    # Asking the second model and hearing again carry on on their own thread after
    # finish has given up - their marks mustn't land on a timeline already done with.
    import threading
    from voice_assistant.timeline import Timeline

    monkeypatch.setattr(speech_to_text, "FINISH_LIMIT", 0.1)
    going = threading.Event()

    class Slow(FakeParakeet):
        def transcribe(self, audio):
            going.wait(2)
            return super().transcribe(audio)

    timeline = Timeline()
    with pytest.raises(TimeoutError):
        _fallback_after_nothing(Slow("Pause."), timeline=timeline)
    going.set()
    for thread in threading.enumerate():
        if thread.name == "nemotron-again":
            thread.join(2)
    assert not {"stt_fallback_started", "stt_fallback_done", "stt_retry_done"} & set(timeline.marks)


# The words heard so far, which a conversation reads while the recording is still being made.

@pytest.mark.parametrize("script", [None, [""], ["You"], ["Thank", "Thank you."], ["."]])
def test_words_gives_real_words_only(script):
    # Nothing heard yet, and words Nemotron imagines in noise (or the start of them), aren't words.
    nemotron = FakeNemotron()
    nemotron.script = script
    assert _heard_pieces(nemotron, 5).words() == ""


def test_words_gives_the_words_once_a_real_one_is_heard():
    nemotron = FakeNemotron()
    nemotron.script = ["", "Set", "Set a"]
    assert _heard_pieces(nemotron, 5).words() == "Set a"


def test_words_can_be_read_while_the_recording_is_still_being_made():
    nemotron = FakeNemotron()
    nemotron.script = ["", "Set", "Set a"]
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    assert transcription.words() == ""
    for piece in _tenths(2):
        transcription.add(piece)
    assert _wait_for(lambda: transcription.words() == "Set")
    transcription.add(_tenths(1)[0])
    assert _wait_for(lambda: transcription.words() == "Set a")
    transcription.cancel()


def test_words_is_empty_once_nemotron_cant_say_its_words():
    # As for quiet_words: what it heard before is no longer to be trusted as the words so far.
    nemotron = _WordsThenFail(working=2)
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    for piece in _tenths(2):
        transcription.add(piece)
    assert _wait_for(lambda: transcription.words() == "Set")
    for piece in _tenths(3):
        transcription.add(piece)
    transcription.cancel()
    assert transcription.words() == ""


# Settling: the last words of a voice heard over a reply, once Nemotron has heard the last of it.

def test_settling_gives_the_words_heard_once_the_stream_is_ended():
    # A short "wait" said over a reply, whose word only comes once Nemotron has the quiet after it.
    import time

    nemotron = FakeNemotron(heard="Wait.")
    fallback = FakeParakeet("Wait.")
    transcription = speech_to_text.NemotronSpeechToText(nemotron, fallback=fallback).listen()
    for piece in _tenths(3):
        transcription.add(piece)
    assert transcription.words() == ""
    assert transcription.settle() == "Wait."
    assert len(nemotron.finished) == 1
    # It's finished: cancelling does nothing more.
    started = time.monotonic()
    transcription.cancel()
    assert time.monotonic() - started < 0.5


@pytest.mark.parametrize("heard", ["", "Thank you.", "."])
def test_settling_on_no_words_never_asks_the_second_model_or_hears_it_again(heard):
    # A cough over a reply: the heaviest hearing the brain has, on every one, would be against what it can run.
    nemotron = FakeNemotron(heard=heard)
    fallback = FakeParakeet("Wait.")
    transcription = speech_to_text.NemotronSpeechToText(nemotron, fallback=fallback,
                                                         please=np.zeros(480, np.float32)).listen()
    for piece in _tenths(3):
        transcription.add(piece)
    assert transcription.settle() == ""
    assert fallback.given == [] and len(nemotron.finished) == 1 and len(nemotron.streams) == 1


def test_settling_a_nemotron_which_fails_gives_nothing_and_never_raises():
    nemotron = FakeNemotron()
    nemotron.fail = RuntimeError("Failed to decode")
    transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
    transcription.add(_tenths(1)[0])
    assert transcription.settle() == ""
    # Not heard again whole, as finish would.
    assert nemotron.finished == []


def test_settling_a_nemotron_which_hangs_gives_nothing_within_its_bound():
    import time

    nemotron = _Hanging()
    try:
        transcription = speech_to_text.NemotronSpeechToText(nemotron).listen()
        transcription.add(_tenths(1)[0])
        started = time.monotonic()
        assert transcription.settle(timeout=0.2) == ""
        transcription.cancel()
        # Neither waited out CANCEL_LIMIT, nor raised.
        assert time.monotonic() - started < 1
    finally:
        nemotron.let_go.set()
