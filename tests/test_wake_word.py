"""
Wake Word Test
Checks the detector listens through the shared microphone stream, that a muted
microphone isn't woken, and that with a voice check only the user's voice wakes it,
using fakes in place of the openWakeWord model and the input stream, and made-up
features.
Needs numpy and soxr installed (as they are on the Pi), and is skipped anywhere they
aren't.
"""

import json
import logging
import math
import os
import threading

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("soxr")

from voice_assistant import microphone as microphone_module
from voice_assistant import voice_check as voice_check_module
from voice_assistant import wake_word as wake_word_module
from voice_assistant.microphone import RATE, Microphone
from voice_assistant.wake_word import CHUNK_SAMPLES, WakeWordDetector


class FakeInputStream:
    """Stands in for sounddevice.InputStream, delivering only what the test feeds it."""

    def __init__(self, callback, **kwargs):
        self.callback = callback

    def start(self):
        pass

    def close(self, ignore_errors=False):
        pass

    def feed(self, samples):
        self.callback(np.zeros((samples, 1), dtype=np.float32), samples, None, None)


class FakePreprocessor:
    """Gives the features of the moment just predicted - every one of them the number of chunks so far."""

    def __init__(self, model):
        self.model = model
        # How many frames each moment's features were asked for.
        self.asked = []

    def get_features(self, frames):
        self.asked.append(frames)
        return np.full((1, frames, voice_check_module.FEATURES), float(len(self.model.chunks)))


class FakeModel:
    """
    Stands in for openWakeWord's Model, giving each chunk the next of a list of scores. It names
    what it loads as openWakeWord 0.6.0 does: a file which exists by its name without ".onnx",
    anything else by the bare name asked for, which must be one of the package's own.
    """

    scores = []
    # How many frames of features the model judges each moment on.
    frames = voice_check_module.DEFAULT_FRAMES
    # The models the package has of its own, as openwakeword.MODELS names them - the last two aren't wake words.
    OWN = ("alexa", "hey_mycroft", "hey_jarvis", "hey_rhasspy", "timer", "weather")

    def __init__(self, wakeword_models, inference_framework):
        self.loaded = wakeword_models
        self.chunks = []
        name = wakeword_models[0]
        if os.path.exists(name):
            self.key = os.path.splitext(os.path.basename(name))[0]
        elif name in FakeModel.OWN:
            self.key = name
        else:
            raise ValueError(f"Could not find pretrained model for model name '{name}'")
        self.model_inputs = {self.key: FakeModel.frames}
        self.preprocessor = FakePreprocessor(self)

    def reset(self):
        pass

    def predict(self, chunk):
        self.chunks.append(len(chunk))
        return {self.key: FakeModel.scores[len(self.chunks) - 1]}


class FakeCheck:
    """Stands in for a trained voice check, giving each moment it's asked about the next of a list of scores."""

    def __init__(self, scores):
        self.scores = list(scores)
        self.asked = []

    def score(self, features):
        self.asked.append(features)
        return self.scores[len(self.asked) - 1]


@pytest.fixture
def models(tmp_path, monkeypatch):
    """
    A project folder of its own, with a hey_nova.onnx model in it - and data files of
    its own for the mute and the voice check.
    """
    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "hey_nova.onnx").write_bytes(b"")
    monkeypatch.setattr(wake_word_module.paths, "MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.setattr(wake_word_module, "MICROPHONE_FILE", str(tmp_path / "microphone.json"))
    monkeypatch.setattr(voice_check_module, "FILE", str(tmp_path / "voice_check.json"))
    monkeypatch.setattr(wake_word_module, "Model", FakeModel)
    return tmp_path / "models"


@pytest.fixture
def stream(monkeypatch):
    """The shared microphone, and a way to feed it chunks a moment after listening starts."""
    streams = []
    monkeypatch.setattr(microphone_module.sd, "InputStream",
                        lambda **kwargs: streams.append(FakeInputStream(**kwargs)) or streams[-1])
    microphone = Microphone(sample_rate=RATE)

    def feed(chunks):
        threading.Timer(0.05, streams[0].feed, args=(chunks * CHUNK_SAMPLES,)).start()

    return microphone, feed


def save_check(models, score, model="hey_nova", frames=voice_check_module.DEFAULT_FRAMES):
    """
    Saves a check which gives every moment the same score, as a real one would be saved.

    Args:
        models: The models folder, from the models fixture - the check goes beside it.
        score: The score it gives, from 0 to 1, but neither.
        model: The wake word model it's for.
        frames: How many frames of features it judges.
    """
    length = frames * voice_check_module.FEATURES
    voice_check_module.save({
        "version": 1, "model": model, "frames": frames,
        "features": voice_check_module.FEATURES,
        "mean": [0.0] * length, "scale": [1.0] * length, "weights": [0.0] * length,
        # With no weights, the score is the bias alone, put through the sigmoid.
        "bias": math.log(score / (1 - score)), "trained": "2026-11-02", "counts": {"pos": 1, "neg": 1},
    }, str(models.parent / "voice_check.json"))


def test_without_openwakeword_the_detector_says_why_it_couldnt_be_imported(monkeypatch, make_config):
    # Not always that it isn't installed - one of its own libraries may be what's missing.
    missing = ImportError("No module named 'tflite_runtime'")
    monkeypatch.setattr(wake_word_module, "Model", None)
    monkeypatch.setattr(wake_word_module, "IMPORT_ERROR", missing)
    with pytest.raises(RuntimeError, match="tflite_runtime") as raised:
        WakeWordDetector(config=make_config())
    assert raised.value.__cause__ is missing


def test_listening_can_be_stopped_while_the_microphone_gives_nothing(monkeypatch, make_config, models):
    # A Pi whose microphone died while it was idle sat in the read of its next moment for good:
    # asked to stop, or to restart from Home Assistant, it never came round to look.
    streams = []
    monkeypatch.setattr(microphone_module.sd, "InputStream",
                        lambda **kwargs: streams.append(FakeInputStream(**kwargs)) or streams[-1])
    # Never opened afresh in the test's time, as a microphone which has gone can't be.
    microphone = Microphone(sample_rate=RATE, stall_timeout=60)
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    FakeModel.scores = [0.1]
    # One moment heard, and then nothing more.
    streams[0].feed(CHUNK_SAMPLES)
    asked, answers = threading.Event(), []
    listening = threading.Thread(target=lambda: answers.append(detector.listen_once(until=asked.is_set)), daemon=True)
    listening.start()
    listening.join(0.6)
    # Still listening: nothing has asked it to stop, and a quiet microphone alone doesn't.
    assert listening.is_alive() and len(detector.model.chunks) == 1
    asked.set()
    listening.join(2)
    assert not listening.is_alive() and answers == [None]
    # Audio which comes back is listened to as ever: the moment from before to catch up on, then the new one.
    FakeModel.scores = [0.1, 0.9]
    detector.model.chunks.clear()
    threading.Timer(0.05, streams[0].feed, args=(CHUNK_SAMPLES,)).start()
    assert detector.listen_once(until=lambda: False) == 0.9
    microphone.close()


def test_the_wake_word_is_heard_through_the_shared_microphone(monkeypatch, make_config, models):
    streams = []
    monkeypatch.setattr(microphone_module.sd, "InputStream",
                        lambda **kwargs: streams.append(FakeInputStream(**kwargs)) or streams[-1])
    FakeModel.scores = [0.1, 0.2, 0.9]

    microphone = Microphone(sample_rate=RATE)
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}),
                                microphone=microphone)
    started_at = microphone.position
    threading.Timer(0.05, streams[0].feed, args=(3 * CHUNK_SAMPLES,)).start()

    assert detector.listen_once() == 0.9
    # Read straight off the stream in 80ms chunks, with no resampling of its own.
    assert detector.model.chunks == [CHUNK_SAMPLES] * 3
    assert detector.heard_at == started_at + 3 * CHUNK_SAMPLES
    # The shared stream is used, rather than one of its own.
    assert len(streams) == 1


def test_the_last_couple_of_seconds_are_caught_up_on_but_cant_wake_it(monkeypatch, make_config, models):
    # Started from nothing, the model couldn't hear "Hey Nova" for about a second
    # after each reply.
    streams = []
    monkeypatch.setattr(microphone_module.sd, "InputStream",
                        lambda **kwargs: streams.append(FakeInputStream(**kwargs)) or streams[-1])
    microphone = Microphone(sample_rate=RATE)
    streams[0].feed(5 * RATE)
    caught_up = int(wake_word_module.CATCH_UP_SECONDS * RATE) // CHUNK_SAMPLES
    # High scores while catching up are the past - Nova's own reply, say - and are ignored.
    FakeModel.scores = [0.9] * caught_up + [0.1, 0.95]

    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    threading.Timer(0.05, streams[0].feed, args=(3 * CHUNK_SAMPLES,)).start()
    assert detector.listen_once() == 0.95
    assert len(detector.model.chunks) == caught_up + 2


def test_the_last_wake_word_is_never_heard_again(monkeypatch, make_config, models):
    streams = []
    monkeypatch.setattr(microphone_module.sd, "InputStream",
                        lambda **kwargs: streams.append(FakeInputStream(**kwargs)) or streams[-1])
    microphone = Microphone(sample_rate=RATE)
    streams[0].feed(5 * RATE)
    FakeModel.scores = [0.9, 0.95]

    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    detector.heard_at = microphone.position - CHUNK_SAMPLES
    threading.Timer(0.05, streams[0].feed, args=(CHUNK_SAMPLES,)).start()
    # Only the one chunk since the last wake word is caught up on, then the new audio.
    assert detector.listen_once() == 0.95
    assert len(detector.model.chunks) == 2


def test_listening_over_a_reply_stops_once_the_reply_has_finished(monkeypatch, make_config, models):
    # Listened for over a reply, so it can be talked over - but only until it ends.
    streams = []
    monkeypatch.setattr(microphone_module.sd, "InputStream",
                        lambda **kwargs: streams.append(FakeInputStream(**kwargs)) or streams[-1])
    microphone = Microphone(sample_rate=RATE)
    FakeModel.scores = [0.1, 0.2, 0.9]
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    detector.heard_at = microphone.position
    streams[0].feed(2 * CHUNK_SAMPLES)

    checks = []
    assert detector.listen_once(until=lambda: checks.append(1) or len(checks) > 2) is None
    assert len(detector.model.chunks) == 2
    # Where the last wake word was heard is left alone, for the recording.
    assert detector.heard_at == microphone.position - 2 * CHUNK_SAMPLES


def test_the_wake_word_said_over_a_reply_is_heard(monkeypatch, make_config, models):
    streams = []
    monkeypatch.setattr(microphone_module.sd, "InputStream",
                        lambda **kwargs: streams.append(FakeInputStream(**kwargs)) or streams[-1])
    microphone = Microphone(sample_rate=RATE)
    FakeModel.scores = [0.1, 0.9]
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    started_at = microphone.position
    threading.Timer(0.05, streams[0].feed, args=(2 * CHUNK_SAMPLES,)).start()

    assert detector.listen_once(until=lambda: False) == 0.9
    assert detector.heard_at == started_at + 2 * CHUNK_SAMPLES


def test_a_muted_microphone_isnt_woken(monkeypatch, make_config, models):
    # The microphone is still read while muted, so where it's got to - which catching
    # up, and the recording after the wake word, go by - stays right.
    streams = []
    monkeypatch.setattr(microphone_module.sd, "InputStream",
                        lambda **kwargs: streams.append(FakeInputStream(**kwargs)) or streams[-1])
    microphone = Microphone(sample_rate=RATE)
    FakeModel.scores = [0.9, 0.95] + [0.9] * 3
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    detector.set_muted(True)
    assert detector.muted

    checks = []
    threading.Timer(0.05, streams[0].feed, args=(2 * CHUNK_SAMPLES,)).start()
    assert detector.listen_once(until=lambda: checks.append(1) or len(checks) > 2) is None
    assert len(detector.model.chunks) == 2 and detector.heard_at is None

    detector.set_muted(False)
    assert not detector.muted
    threading.Timer(0.05, streams[0].feed, args=(CHUNK_SAMPLES,)).start()
    assert detector.listen_once() == 0.9
    assert detector.heard_at == microphone.position


def test_mute_lasts_through_a_restart(make_config, models):
    config = make_config(assistant={"wake_word": "Hey Nova"})
    WakeWordDetector(config=config).set_muted(True)
    assert json.loads((models.parent / "microphone.json").read_text()) == {"muted": True}
    restarted = WakeWordDetector(config=config)
    assert restarted.muted

    restarted.set_muted(False)
    assert not WakeWordDetector(config=config).muted


def warnings(caplog):
    return [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]


@pytest.mark.parametrize("asked, key, phrase", [
    ("Hey Jarvis", "hey_jarvis", "Hey Jarvis"), ("Alexa", "alexa", "Alexa"),
    ("Hey Mycroft", "hey_mycroft", "Hey Mycroft"), ("Hey Rhasspy", "hey_rhasspy", "Hey Rhasspy"),
    # Written by hand in the settings, in any case and spacing.
    ("hey  mycroft", "hey_mycroft", "Hey Mycroft")])
def test_a_stock_wake_word_loads_openwakewords_own_model_and_warns_of_nothing(make_config, models, stream, caplog,
                                                                             asked, key, phrase):
    # Only "Hey Jarvis" could be had, as the stand-in, and that with a warning of a missing model.
    microphone, feed = stream
    FakeModel.scores = [0.1, 0.9]
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        detector = WakeWordDetector(config=make_config(assistant={"wake_word": asked}), microphone=microphone)
        assert detector.model.loaded == [key] and detector.wake_word_key == key
        assert detector.wake_word_phrase == phrase and not detector.stand_in
        # It scores under the name it was loaded by, which is what's listened for.
        feed(2)
        assert detector.listen_once() == 0.9
    assert warnings(caplog) == []


def test_a_wake_word_with_no_model_anywhere_stands_in_and_the_warning_names_the_stock_choices(make_config, models,
                                                                                             caplog):
    # A fresh install has no custom model yet, and used to fail to start at all.
    (models / "hey_nova.onnx").unlink()
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}))
    assert detector.wake_word_phrase == "Hey Jarvis" and detector.stand_in
    assert detector.model.loaded == ["hey_jarvis"] and detector.wake_word_key == "hey_jarvis"
    [warning] = warnings(caplog)
    assert "'Hey Nova'" in warning and "listening for 'Hey Jarvis'" in warning
    assert "Hey Jarvis, Alexa, Hey Mycroft or Hey Rhasspy" in warning
    # The guide it names is a page of its own, not a heading of the README.
    assert warning.endswith("(see the wake-word guide)")


def test_a_model_of_the_users_own_is_what_loads_even_under_a_stock_wake_words_name(make_config, models, caplog):
    (models / "hey_jarvis.onnx").write_bytes(b"")
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Jarvis"}))
    assert detector.model.loaded == [str(models / "hey_jarvis.onnx")] and detector.wake_word_key == "hey_jarvis"
    assert detector.wake_word_phrase == "Hey Jarvis" and not detector.stand_in
    assert warnings(caplog) == []


def test_a_wake_word_with_its_own_model_isnt_a_stand_in(make_config, models):
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}))
    assert detector.model.loaded == [str(models / "hey_nova.onnx")] and detector.wake_word_key == "hey_nova"
    assert detector.wake_word_phrase == "Hey Nova" and not detector.stand_in


def wake_word_log(caplog):
    return [record.getMessage() for record in caplog.records if record.name == wake_word_module.__name__]


def test_with_no_voice_check_it_wakes_as_before(make_config, models, stream, caplog):
    microphone, feed = stream
    FakeModel.scores = [0.1, 0.9]
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
        assert detector.voice_check is None and detector.voice_check_threshold == 0.2
        feed(2)
        assert detector.listen_once() == 0.9
    assert wake_word_log(caplog)[-1] == "Wake word detected! (confidence: 0.90)"
    assert not [record for record in caplog.records if record.levelno >= logging.WARNING]


def test_a_wake_not_in_the_users_voice_doesnt_wake_and_says_both_scores(make_config, models, stream, caplog):
    microphone, feed = stream
    save_check(models, 0.04)
    FakeModel.scores = [0.1, 0.81, 0.3]
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    assert detector.voice_check is not None
    # Only what listening says, whatever level an earlier test left the logger at.
    caplog.clear()

    feed(3)
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        # Listening goes on past it, as if nothing was heard.
        assert detector.listen_once(until=lambda: len(detector.model.chunks) == 3) is None
    assert detector.heard_at is None
    assert wake_word_log(caplog) == ["Heard 'Hey Nova' (0.81) but not in your voice (0.04), so not waking"]


def test_a_wake_in_the_users_voice_wakes_and_says_both_scores(make_config, models, stream, caplog):
    microphone, feed = stream
    save_check(models, 0.6)
    FakeModel.scores = [0.1, 0.9]
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    started_at = microphone.position

    feed(2)
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        assert detector.listen_once() == 0.9
    assert detector.heard_at == started_at + 2 * CHUNK_SAMPLES
    assert wake_word_log(caplog)[-1] == "Wake word detected! (confidence: 0.90, voice: 0.60)"


@pytest.mark.parametrize("voice, woken", [(0.3, True), (0.29, False)])
def test_the_check_must_score_at_or_above_its_setting(make_config, models, stream, voice, woken):
    microphone, feed = stream
    FakeModel.scores = [0.9, 0.1]
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    detector.voice_check = FakeCheck([voice])
    detector.voice_check_threshold = 0.3

    feed(2)
    heard = detector.listen_once(until=lambda: len(detector.model.chunks) == 2)
    assert heard == (0.9 if woken else None)


def test_a_setting_of_0_wakes_without_asking_the_check(make_config, models, stream):
    microphone, feed = stream
    FakeModel.scores = [0.9]
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    detector.voice_check = check = FakeCheck([0.0])
    detector.voice_check_threshold = 0

    feed(1)
    assert detector.listen_once() == 0.9
    assert check.asked == []


def test_muted_nothing_wakes_it_and_the_check_isnt_asked(make_config, models, stream):
    microphone, feed = stream
    FakeModel.scores = [0.9, 0.95]
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    detector.voice_check = check = FakeCheck([1.0, 1.0])
    detector.set_muted(True)

    feed(2)
    assert detector.listen_once(until=lambda: len(detector.model.chunks) == 2) is None
    assert check.asked == [] and detector.heard_at is None


def test_the_check_is_asked_about_the_moment_the_wake_word_scored(make_config, models, stream):
    microphone, feed = stream
    # The wake word scores over two moments in a row, and only the second is the user's voice.
    FakeModel.scores = [0.1, 0.9, 0.95]
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    detector.voice_check = check = FakeCheck([0.05, 0.7])
    started_at = microphone.position

    feed(3)
    assert detector.listen_once() == 0.95
    assert detector.heard_at == started_at + 3 * CHUNK_SAMPLES
    # The features of the second and third chunks, a window of the wake word model's own size.
    assert [features.shape for features in check.asked] == [(1, 16, 96)] * 2
    assert [features[0, 0, 0] for features in check.asked] == [2.0, 3.0]


def test_a_check_which_goes_wrong_lets_the_wake_through(make_config, models, stream, caplog):
    # The user shut out by a fault is worse than a film waking Nova.
    class Broken:
        def score(self, features):
            raise ValueError("1536 features, but the voice check was trained on 1152")

    microphone, feed = stream
    FakeModel.scores = [0.9]
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    detector.voice_check = Broken()

    feed(1)
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        assert detector.listen_once() == 0.9
    warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    # With the kind of fault, as a KeyError's message alone is just the key.
    assert len(warnings) == 1 and "ValueError('1536 features" in warnings[0]
    assert wake_word_log(caplog)[-1] == "Wake word detected! (confidence: 0.90)"


@pytest.mark.parametrize("model, frames", [("hey_jarvis", 16), ("hey_nova", 12)], ids=["model", "frames"])
def test_a_check_for_another_wake_word_model_isnt_used(make_config, models, stream, caplog, monkeypatch,
                                                       model, frames):
    # Its features would mean nothing to the check, so any voice wakes Nova, as with no check.
    microphone, feed = stream
    save_check(models, 0.04, model=model)
    monkeypatch.setattr(FakeModel, "frames", frames)
    FakeModel.scores = [0.9]
    with caplog.at_level(logging.WARNING, logger=voice_check_module.__name__):
        detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    assert detector.voice_check is None
    assert len(caplog.records) == 1

    feed(1)
    assert detector.listen_once() == 0.9


def test_the_check_is_given_the_wake_word_models_own_window(make_config, models, stream, monkeypatch):
    # A wake word model which judges 8 frames, not the usual 16, so a 16 written in
    # anywhere would ask for the wrong window - and the check, failing on it, would let
    # the wake through.
    microphone, feed = stream
    monkeypatch.setattr(FakeModel, "frames", 8)
    save_check(models, 0.04, frames=8)
    FakeModel.scores = [0.9, 0.1]
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    assert detector.voice_check is not None

    feed(2)
    assert detector.listen_once(until=lambda: len(detector.model.chunks) == 2) is None
    assert detector.model.preprocessor.asked == [8]


def test_a_stopped_hey_nova_is_logged_once_however_many_moments_it_scores(make_config, models, stream, caplog):
    # One "Hey Nova" scores over several 80ms moments in a row, and each is judged - but
    # it's one utterance to count. The next, after the score has dropped, is logged again.
    microphone, feed = stream
    FakeModel.scores = [0.81, 0.9, 0.85, 0.1, 0.8, 0.7]
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    detector.voice_check = check = FakeCheck([0.04, 0.06, 0.05, 0.03, 0.02])
    caplog.clear()

    feed(6)
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        assert detector.listen_once(until=lambda: len(detector.model.chunks) == 6) is None
    # Every moment over the wake setting is still asked about.
    assert len(check.asked) == 5
    assert wake_word_log(caplog) == ["Heard 'Hey Nova' (0.81) but not in your voice (0.04), so not waking",
                                     "Heard 'Hey Nova' (0.80) but not in your voice (0.03), so not waking"]


def test_a_later_moment_in_the_users_voice_still_wakes_it_after_a_stopped_one(make_config, models, stream):
    microphone, feed = stream
    FakeModel.scores = [0.81, 0.9]
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    detector.voice_check = FakeCheck([0.04, 0.5])

    feed(2)
    assert detector.listen_once() == 0.9


def detector_over(make_config, microphone, playing):
    """A detector whose satellite says whether it's making a sound with playing, and a check which says no."""
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone,
                                playing=playing)
    detector.voice_check = FakeCheck([0.04])
    return detector


def test_over_novas_own_sound_the_wake_word_alone_wakes_it(make_config, models, stream, caplog):
    # An alarm ringing, a reply or music: the user's voice is mixed with the speaker's,
    # and the wake word is how they stop it - with the brain away, the only way.
    microphone, feed = stream
    FakeModel.scores = [0.81]
    detector = detector_over(make_config, microphone, lambda: True)
    caplog.clear()

    feed(1)
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        assert detector.listen_once() == 0.81
    assert wake_word_log(caplog)[-1] == ("Wake word detected! (confidence: 0.81, voice: 0.04 - not checked, "
                                         "over Nova's own sound)")


def test_with_nothing_of_its_own_playing_the_check_applies(make_config, models, stream):
    microphone, feed = stream
    FakeModel.scores = [0.81]
    detector = detector_over(make_config, microphone, lambda: False)

    feed(1)
    assert detector.listen_once(until=lambda: len(detector.model.chunks) == 1) is None
    assert detector.heard_at is None


def test_when_it_cant_tell_whether_nova_is_making_a_sound_the_wake_word_counts(make_config, models, stream, caplog):
    def playing():
        raise RuntimeError("the speaker has gone")

    microphone, feed = stream
    FakeModel.scores = [0.81]
    detector = detector_over(make_config, microphone, playing)

    feed(1)
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        assert detector.listen_once() == 0.81
    warnings = [record.getMessage() for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 1 and "RuntimeError('the speaker has gone')" in warnings[0]


def test_whats_playing_is_only_asked_when_the_check_would_stop_a_wake(make_config, models, stream):
    # It's asked on the listening thread, so never on an ordinary moment, nor when the
    # check lets the wake through anyway.
    asked = []
    microphone, feed = stream
    FakeModel.scores = [0.1, 0.2, 0.9, 0.95]
    detector = detector_over(make_config, microphone, lambda: asked.append(1) or False)
    detector.voice_check = FakeCheck([0.04, 0.6])

    feed(4)
    assert detector.listen_once() == 0.95
    assert asked == [1]


# A wake dropped under the bar raised while something plays in the room

DROPPED = "Heard 'Hey Nova' ({score}) but something's playing in the room, where it needs 0.75 rather than the usual 0.5, so not waking"


def raised_bar(make_config, microphone, usual=0.5):
    """A detector told what the brain says while something plays in its room: 0.75 in force, and the usual bar beside it."""
    detector = WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"}), microphone=microphone)
    detector.sensitivity = 0.75
    detector.usual_sensitivity = usual
    return detector


def test_a_wake_dropped_under_the_raised_bar_is_logged_once_with_both_bars_and_the_voice_score(make_config, models,
                                                                                              stream, caplog):
    # It left no trace at all, so how many "Hey Nova"s the raised bar cost couldn't be counted.
    microphone, feed = stream
    # One "Hey Nova" scores over several moments in a row: logged once, as it ends, by its highest.
    FakeModel.scores = [0.1, 0.6, 0.7, 0.65, 0.2, 0.55, 0.1, 0.3]
    detector = raised_bar(make_config, microphone)
    detector.voice_check = check = FakeCheck([0.31, 0.12])
    caplog.clear()

    feed(8)
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        assert detector.listen_once(until=lambda: len(detector.model.chunks) == 8) is None
    assert wake_word_log(caplog) == [DROPPED.format(score="0.70") + " (voice: 0.31)",
                                     DROPPED.format(score="0.55") + " (voice: 0.12)"]
    # The voice is scored once for each, at its first moment, as the check would have judged it.
    assert len(check.asked) == 2 and check.asked[0][0, 0, 0] == 2.0 and check.asked[1][0, 0, 0] == 6.0
    assert detector.heard_at is None


def test_a_wake_which_climbs_past_the_usual_bar_on_its_way_to_the_raised_one_isnt_one_dropped(make_config, models,
                                                                                             stream, caplog):
    # Every "Hey Nova" which wakes it passes through the lower scores first.
    microphone, feed = stream
    FakeModel.scores = [0.1, 0.6, 0.7, 0.9]
    detector = raised_bar(make_config, microphone)
    caplog.clear()
    feed(4)
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        assert detector.listen_once() == 0.9
    assert wake_word_log(caplog) == ["Listening for 'Hey Nova'...", "Wake word detected! (confidence: 0.90)"]


def test_one_the_voice_check_refuses_at_the_raised_bar_is_only_the_checks_line(make_config, models, stream, caplog):
    microphone, feed = stream
    FakeModel.scores = [0.6, 0.8, 0.6, 0.1]
    detector = raised_bar(make_config, microphone)
    detector.voice_check = FakeCheck([0.04, 0.05])
    caplog.clear()
    feed(4)
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        assert detector.listen_once(until=lambda: len(detector.model.chunks) == 4) is None
    # Neither its climb to the raised bar nor its tail after it is one dropped: it's one "Hey Nova".
    assert wake_word_log(caplog) == ["Heard 'Hey Nova' (0.80) but not in your voice (0.05), so not waking"]


def test_with_no_voice_check_a_dropped_wake_is_logged_without_a_voice_score(make_config, models, stream, caplog):
    microphone, feed = stream
    FakeModel.scores = [0.6, 0.1]
    detector = raised_bar(make_config, microphone)
    caplog.clear()
    feed(2)
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        assert detector.listen_once(until=lambda: len(detector.model.chunks) == 2) is None
    assert wake_word_log(caplog) == [DROPPED.format(score="0.60")]


@pytest.mark.parametrize("usual", [None, 0.75], ids=["an older brain says none", "nothing playing"])
def test_nothing_is_logged_as_dropped_with_no_bar_raised_or_none_known(make_config, models, stream, caplog, usual):
    microphone, feed = stream
    FakeModel.scores = [0.6, 0.7, 0.1]
    detector = raised_bar(make_config, microphone, usual=usual)
    assert WakeWordDetector(config=make_config(assistant={"wake_word": "Hey Nova"})).usual_sensitivity is None
    caplog.clear()
    feed(3)
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        assert detector.listen_once(until=lambda: len(detector.model.chunks) == 3) is None
    assert wake_word_log(caplog) == []


def test_muted_nothing_is_logged_as_dropped_and_the_voice_isnt_scored(make_config, models, stream, caplog):
    microphone, feed = stream
    FakeModel.scores = [0.6, 0.7, 0.1]
    detector = raised_bar(make_config, microphone)
    detector.voice_check = check = FakeCheck([0.3])
    detector.set_muted(True)
    caplog.clear()
    feed(3)
    with caplog.at_level(logging.INFO, logger=wake_word_module.__name__):
        assert detector.listen_once(until=lambda: len(detector.model.chunks) == 3) is None
    assert wake_word_log(caplog) == [] and check.asked == []
