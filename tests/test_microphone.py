"""
Microphone Test
Checks the shared microphone stream - each reader keeping its own place, getting
going again after the microphone goes quiet, and when a recording should stop -
using a fake in place of the real input stream, so no sound card is needed. Needs
numpy and soxr installed (as they are on the Pi), and is skipped anywhere they aren't.
"""

import logging
import threading
import time
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("soxr")

from voice_assistant import microphone as microphone_module
from voice_assistant import recording
from voice_assistant.microphone import FRAME, RATE, Microphone


class FakeInputStream:
    """
    Stands in for sounddevice.InputStream. Captures nothing by itself - the test
    hands it audio through feed(), which calls back just as PortAudio would.
    """

    opened = []
    # How many of the next attempts to open a stream should fail, as they do while
    # the microphone is unplugged.
    failures = 0

    def __init__(self, callback, **settings):
        if FakeInputStream.failures:
            FakeInputStream.failures -= 1
            raise OSError("No such device")
        self.callback = callback
        self.settings = settings
        self.closed = False
        FakeInputStream.opened.append(self)

    def start(self):
        pass

    def close(self, ignore_errors=False):
        self.closed = True

    def feed(self, samples, time_info=None):
        """Delivers 16-bit sample values as one captured block."""
        self.callback(as_captured(samples).reshape(-1, 1), len(samples), time_info, None)


def as_captured(samples):
    """
    16-bit sample values as the float32 audio a stream captures, nudged so they
    come back out of the conversion to 16-bit exactly.
    """
    return (np.asarray(samples, dtype=np.float32) + 0.5) / 32767


def feed_frames(stream, frames, value):
    """Delivers some 30ms frames of one steady sample value."""
    for _ in range(frames):
        stream.feed(np.full(FRAME, value))


@pytest.fixture
def streams(monkeypatch):
    FakeInputStream.opened = []
    FakeInputStream.failures = 0
    monkeypatch.setattr(microphone_module.sd, "InputStream", FakeInputStream)
    return FakeInputStream.opened


def wait_for(condition, timeout=2.0):
    """Waits for something another thread is doing to happen."""
    give_up_at = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < give_up_at, "timed out waiting"
        time.sleep(0.005)


# The echo canceller's timestamps

class FakeEcho:
    """Stands in for the echo canceller, keeping when each block was said to be heard."""

    def __init__(self):
        self.heard_at = []

    def process(self, samples, adc_time):
        self.heard_at.append(adc_time)
        return samples


def test_a_block_is_stamped_with_portaudios_own_time(streams):
    echo = FakeEcho()
    Microphone(sample_rate=RATE, echo=echo)
    streams[0].time = 50.0

    streams[0].feed(np.zeros(FRAME), SimpleNamespace(inputBufferAdcTime=49.9))

    assert echo.heard_at == [49.9]


def test_a_block_windows_gave_no_time_is_stamped_from_the_streams_clock(streams):
    # Windows' ordinary sound system says 0 or 0.03 for every block, whatever the clock
    # says, and with those the canceller never lined up, so the voice never cut in at the PC.
    echo = FakeEcho()
    Microphone(sample_rate=RATE, echo=echo)
    streams[0].time = 10293.0

    streams[0].feed(np.zeros(FRAME), SimpleNamespace(inputBufferAdcTime=0.0))
    streams[0].feed(np.zeros(FRAME), SimpleNamespace(inputBufferAdcTime=0.03))

    assert echo.heard_at == [pytest.approx(10293.0 - FRAME / RATE)] * 2


# Reading

def test_readers_each_keep_their_own_place(streams):
    microphone = Microphone(sample_rate=RATE)
    first = microphone.listen()
    streams[0].feed(np.arange(0, 480))
    second = microphone.listen()
    streams[0].feed(np.arange(480, 960))

    assert list(first.read(960)) == list(range(0, 960))
    assert list(second.read(480)) == list(range(480, 960))


def test_audio_heard_before_now_can_still_be_read(streams):
    microphone = Microphone(sample_rate=RATE)
    streams[0].feed(np.arange(0, 1000))

    reader = microphone.listen(start=microphone.position - 300)
    assert list(reader.read(300)) == list(range(700, 1000))


def test_reading_waits_for_audio_not_yet_heard(streams):
    microphone = Microphone(sample_rate=RATE)
    reader = microphone.listen()
    threading.Timer(0.05, streams[0].feed, args=(np.arange(480),)).start()

    assert list(reader.read(480)) == list(range(480))


def test_the_buffer_wraps_around_without_mixing_anything_up(streams):
    microphone = Microphone(sample_rate=RATE, buffer_seconds=0.1)  # 1600 samples
    reader = microphone.listen()
    streams[0].feed(np.arange(0, 1000))
    assert list(reader.read(1000)) == list(range(0, 1000))

    streams[0].feed(np.arange(1000, 2000))
    assert list(reader.read(1000)) == list(range(1000, 2000))


def test_a_reader_left_too_far_behind_skips_to_the_oldest_audio(streams):
    microphone = Microphone(sample_rate=RATE, buffer_seconds=0.1)  # 1600 samples
    reader = microphone.listen()
    for start in range(0, 3000, 500):
        streams[0].feed(np.arange(start, start + 500))

    assert list(reader.read(100)) == list(range(1400, 1500))
    assert reader.position == 1500


def test_the_input_buffer_holds_more_than_one_burst_from_the_pi(streams):
    # The Pi's shared input once handed audio over 125ms at a time, and a buffer of
    # just that overflowed at the slightest delay, losing a fifth of what was heard.
    Microphone(sample_rate=48000)
    assert streams[0].settings["latency"] >= 0.25


def test_captured_audio_is_kept_at_16khz(streams):
    microphone = Microphone(sample_rate=48000)
    # A second of audio at 48kHz, in the 30ms blocks the stream delivers.
    for _ in range(round(1 / 0.03)):
        streams[0].feed(np.full(1440, 1000))

    # The resampler holds a few milliseconds back until it hears what follows.
    assert 15500 < microphone.position <= 16000


def test_full_scale_audio_is_clipped_rather_than_wrapping_around(streams):
    # Resampling a jump from full scale negative to full scale positive overshoots
    # past 1.0, and converting that to 16-bit without clipping wrapped it round to
    # the opposite extreme - a loud click in what the wake word model was hearing.
    microphone = Microphone(sample_rate=48000)
    step = np.concatenate([np.full(24000, -1.0), np.full(24000, 1.0)]).astype(np.float32)
    for start in range(0, len(step), 1440):
        streams[0].callback(step[start:start + 1440].reshape(-1, 1), 1440, None, None)

    heard = microphone.listen(start=0).read(microphone.position)
    first_positive = int(np.argmax(heard > 0))
    assert np.all(heard[:first_positive] <= 0) and np.all(heard[first_positive:] > 0)


# Recovering

def test_a_microphone_which_goes_quiet_is_reopened(streams):
    # Unplugging the microphone used to leave the assistant deaf until it was
    # restarted, since nothing noticed the stream had stopped delivering audio.
    microphone = Microphone(sample_rate=RATE, stall_timeout=0.1)
    reader = microphone.listen()

    def plug_back_in():
        wait_for(lambda: len(streams) == 2)
        streams[1].feed(np.arange(480))
    threading.Thread(target=plug_back_in, daemon=True).start()

    assert list(reader.read(480)) == list(range(480))
    wait_for(lambda: streams[0].closed)

    # A late block from the old stream is thrown away rather than mixed in.
    position = microphone.position
    streams[0].feed(np.arange(480))
    assert microphone.position == position


def test_starts_without_a_microphone_and_picks_it_up_later(streams):
    FakeInputStream.failures = 1
    microphone = Microphone(sample_rate=RATE, stall_timeout=0.05)
    assert streams == []

    reader = microphone.listen()

    def plug_in():
        wait_for(lambda: len(streams) == 1)
        streams[0].feed(np.arange(480))
    threading.Thread(target=plug_in, daemon=True).start()

    assert list(reader.read(480)) == list(range(480))


# Opened only when needed

def test_an_on_demand_microphone_opens_only_when_held(streams):
    # The PC's: an open stream keeps Windows awake, and its microphone light on.
    microphone = Microphone(sample_rate=RATE, always_open=False)
    assert streams == []

    microphone.hold()
    assert len(streams) == 1 and not streams[0].closed
    microphone.hold()
    microphone.release()
    assert len(streams) == 1 and not streams[0].closed

    microphone.release()
    wait_for(lambda: streams[0].closed)
    assert len(streams) == 1


def test_the_pis_microphone_stays_open_through_a_recording(streams):
    microphone = Microphone(sample_rate=RATE)
    assert len(streams) == 1
    microphone.hold()
    microphone.release()
    assert len(streams) == 1 and not streams[0].closed and microphone._stream is streams[0]


def test_each_hold_opens_a_fresh_stream(streams):
    # So the PC waking from sleep, or a headset plugged in, is picked up by the next press.
    microphone = Microphone(sample_rate=RATE, always_open=False)
    microphone.hold()
    microphone.release()
    microphone.hold()

    assert len(streams) == 2
    wait_for(lambda: streams[0].closed)
    assert not streams[1].closed
    # Each on whichever device is the default as it opens, not the one the first had.
    assert streams[0].settings["device"] is None and streams[1].settings["device"] is None


def test_reading_after_a_reopen_gets_new_audio(streams):
    microphone = Microphone(sample_rate=RATE, stall_timeout=1.0, always_open=False)
    microphone.hold()
    streams[0].feed(np.arange(0, 480))
    microphone.release()
    closed_at = microphone.position
    # A late block from the closed stream is thrown away rather than mixed in.
    streams[0].feed(np.arange(5000, 5480))
    # As if the PC had sat idle for an hour, which mustn't count as the new stream stalling.
    microphone._last_activity -= 3600

    microphone.hold()
    assert microphone.position >= closed_at
    reader = microphone.listen()
    # After a slice or two of waiting, which is when a stall is looked for.
    threading.Timer(0.4, streams[1].feed, args=(np.arange(1000, 1480),)).start()

    assert list(reader.read(480)) == list(range(1000, 1480))
    assert len(streams) == 2


def test_a_released_microphone_is_never_reopened_as_stalled(streams):
    microphone = Microphone(sample_rate=RATE, always_open=False)
    microphone._recover()
    assert streams == []

    microphone.hold()
    microphone.release()
    microphone._recover()
    assert len(streams) == 1
    # Held, it is.
    microphone.hold()
    microphone._recover()
    assert len(streams) == 3


# Recording

class FakeDetector:
    """Takes any frame above 1000 to be speech, so a test decides what's speech by what it feeds."""

    threshold = 0.5

    def __init__(self):
        self.resets = 0

    def reset(self):
        self.resets += 1

    def speech_probability(self, frame):
        return 1.0 if frame.mean() > 1000 else 0.0


class FakeTimeline:
    def __init__(self):
        self.marks = {}

    def mark(self, stage, at=None):
        self.marks[stage] = at


SPEECH, QUIET = 2000, 0


def record(microphone, **kwargs):
    """record_until_silence with short, round settings, all in whole 30ms frames."""
    settings = dict(silence_duration=10 * FRAME / RATE, speech_timeout=20 * FRAME / RATE,
                    timeout=100 * FRAME / RATE, min_speech=4 * FRAME / RATE)
    settings.update(kwargs)
    return recording.record_until_silence(microphone, FakeDetector(), **settings)


def test_recording_stops_once_the_user_goes_quiet(streams):
    microphone = Microphone(sample_rate=RATE)
    listen_from = microphone.position
    feed_frames(streams[0], 5, QUIET)
    feed_frames(streams[0], 20, SPEECH)
    feed_frames(streams[0], 100, QUIET)

    timeline = FakeTimeline()
    audio = record(microphone, listen_from=listen_from, timeline=timeline)

    # Up to the end of the speech, and the silence which ended it.
    assert len(audio) == (5 + 20 + 10) * FRAME
    assert {"recording_started", "speech_started", "speech_ended", "recording_stopped"} <= set(timeline.marks)


def test_a_recording_keeps_the_moment_before_listening_started(streams):
    # "Hey Nova what time is it", said in one breath, has usually reached "what"
    # by the time the wake word is detected.
    microphone = Microphone(sample_rate=RATE)
    feed_frames(streams[0], 10, SPEECH)
    listen_from = microphone.position
    feed_frames(streams[0], 20, SPEECH)
    feed_frames(streams[0], 100, QUIET)

    audio = record(microphone, listen_from=listen_from, keep_before=10 * FRAME / RATE)

    assert len(audio) == (10 + 20 + 10) * FRAME
    assert np.all(audio[:10 * FRAME] > 0.05)


def test_speech_from_before_listening_started_does_not_start_the_recording(streams):
    # The end of the wake word is in the moment kept from before it was detected,
    # and mustn't count as the user going on to say something.
    microphone = Microphone(sample_rate=RATE)
    feed_frames(streams[0], 10, SPEECH)
    listen_from = microphone.position
    feed_frames(streams[0], 100, QUIET)

    audio = record(microphone, listen_from=listen_from, keep_before=10 * FRAME / RATE)
    assert len(audio) == 0


def test_a_sound_too_short_to_be_speech_does_not_start_the_recording(streams):
    # Like the listening sound, which the microphone hears as well.
    microphone = Microphone(sample_rate=RATE)
    listen_from = microphone.position
    feed_frames(streams[0], 3, SPEECH)
    feed_frames(streams[0], 100, QUIET)

    assert len(record(microphone, listen_from=listen_from)) == 0


def test_recording_stops_at_the_timeout_if_the_user_keeps_talking(streams):
    microphone = Microphone(sample_rate=RATE)
    listen_from = microphone.position
    feed_frames(streams[0], 120, SPEECH)

    assert len(record(microphone, listen_from=listen_from, timeout=50 * FRAME / RATE)) == 50 * FRAME


def test_a_pause_after_the_wake_word_drops_what_came_before_it(streams):
    # Kept from before listening started, the end of "Nova" came out of Whisper as
    # "Turn over, set a one minute timer", which then wasn't recognised as a timer.
    microphone = Microphone(sample_rate=RATE)
    feed_frames(streams[0], 10, SPEECH)           # the end of the wake word
    listen_from = microphone.position
    feed_frames(streams[0], 15, QUIET)            # waiting for the listening sound
    feed_frames(streams[0], 20, SPEECH)
    feed_frames(streams[0], 100, QUIET)

    audio = record(microphone, listen_from=listen_from, keep_before=10 * FRAME / RATE)

    lead_in = int(microphone_module.LEAD_IN_SECONDS * RATE)
    assert len(audio) == lead_in + (20 + 10) * FRAME
    assert np.all(np.abs(audio[:lead_in]) < 0.01)


# What's heard, handed over as the recording is made - so speech-to-text can be
# working out the words while the user is still saying them.

def record_hearing(microphone, **kwargs):
    """Records, keeping each piece of audio handed over along the way."""
    heard = []
    audio = record(microphone, heard=heard.append, **kwargs)
    return audio, heard


def test_the_recording_is_handed_over_as_its_made_not_at_the_end(streams):
    microphone = Microphone(sample_rate=RATE)
    listen_from = microphone.position
    feed_frames(streams[0], 5, QUIET)
    feed_frames(streams[0], 20, SPEECH)
    feed_frames(streams[0], 100, QUIET)

    audio, heard = record_hearing(microphone, listen_from=listen_from)

    # Everything up to the moment the user was found to be talking, then each frame
    # as it comes - adding up to exactly the recording.
    assert len(heard) == 1 + (20 - 4) + 10
    assert np.array_equal(np.concatenate(heard), audio)


def test_whats_handed_over_keeps_the_moment_before_listening_started(streams):
    microphone = Microphone(sample_rate=RATE)
    feed_frames(streams[0], 10, SPEECH)
    listen_from = microphone.position
    feed_frames(streams[0], 20, SPEECH)
    feed_frames(streams[0], 100, QUIET)

    audio, heard = record_hearing(microphone, listen_from=listen_from, keep_before=10 * FRAME / RATE)

    assert len(audio) == (10 + 20 + 10) * FRAME
    assert np.array_equal(np.concatenate(heard), audio)


def test_the_end_of_the_wake_word_is_never_handed_over_after_a_pause(streams):
    # It came out of speech-to-text as "Turn over," - and once handed over, it
    # couldn't be taken back.
    microphone = Microphone(sample_rate=RATE)
    feed_frames(streams[0], 10, SPEECH)
    listen_from = microphone.position
    feed_frames(streams[0], 15, QUIET)
    feed_frames(streams[0], 20, SPEECH)
    feed_frames(streams[0], 100, QUIET)

    audio, heard = record_hearing(microphone, listen_from=listen_from, keep_before=10 * FRAME / RATE)

    lead_in = int(microphone_module.LEAD_IN_SECONDS * RATE)
    assert len(audio) == lead_in + (20 + 10) * FRAME
    assert np.array_equal(np.concatenate(heard), audio)


def test_nothing_is_handed_over_when_the_user_never_starts_talking(streams):
    # A false wake word costs speech-to-text nothing.
    microphone = Microphone(sample_rate=RATE)
    feed_frames(streams[0], 10, SPEECH)
    listen_from = microphone.position
    feed_frames(streams[0], 100, QUIET)

    audio, heard = record_hearing(microphone, listen_from=listen_from, keep_before=10 * FRAME / RATE)
    assert len(audio) == 0 and heard == []


def test_everything_is_handed_over_when_the_user_talks_until_the_timeout(streams):
    microphone = Microphone(sample_rate=RATE)
    listen_from = microphone.position
    feed_frames(streams[0], 120, SPEECH)

    audio, heard = record_hearing(microphone, listen_from=listen_from, timeout=50 * FRAME / RATE)
    assert len(audio) == 50 * FRAME
    assert np.array_equal(np.concatenate(heard), audio)


def test_the_times_it_overflowed_are_counted(streams):
    microphone = Microphone(sample_rate=RATE)
    block = np.zeros((480, 1), dtype=np.float32)
    streams[0].callback(block, 480, None, SimpleNamespace(input_overflow=True))
    streams[0].callback(block, 480, None, SimpleNamespace(input_overflow=False))
    assert microphone.overflowed.total == 1
    microphone.close()


class FakeCaptureDevice:
    """AVCaptureDevice's two class methods: how the permission stands, and asking for it."""

    def __init__(self, status):
        self.status = status
        self.asked = []
        self.raises = None

    def authorizationStatusForMediaType_(self, media):
        if self.raises is not None:
            raise self.raises
        self.asked.append(("status", media))
        return self.status

    def requestAccessForMediaType_completionHandler_(self, media, handler):
        if self.raises is not None:
            raise self.raises
        self.asked.append(("request", media))
        self.handler = handler


def av_foundation(status):
    """Stands in for PyObjC's AVFoundation, which is only on a Mac."""
    return SimpleNamespace(AVCaptureDevice=FakeCaptureDevice(status), AVMediaTypeAudio="soun")


@pytest.mark.parametrize("status, permission", [(0, "unasked"), (1, "refused"), (2, "refused"), (3, "allowed"),
                                                (7, None)])
def test_a_mac_says_how_it_stands_on_the_microphone(status, permission):
    # macOS hands a refused app silence rather than failing its stream, so only asking tells.
    av = av_foundation(status)
    assert microphone_module.mac_permission(av) == permission
    # Asked of the microphone, not the camera.
    assert av.AVCaptureDevice.asked == [("status", "soun")]


def test_a_permission_which_cant_be_asked_is_not_a_refusal(monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    av = av_foundation(3)
    av.AVCaptureDevice.raises = RuntimeError("no tccd")
    assert microphone_module.mac_permission(av) is None
    # Asked at every press, so never louder than this: whoever asks says it once.
    assert [(record.levelname, record.getMessage()) for record in caplog.records] == [
        ("DEBUG", "Couldn't ask macOS whether Nova may use the microphone (RuntimeError)")]

    # Off a Mac nothing is asked or imported, and nothing is logged.
    caplog.clear()
    monkeypatch.setattr(microphone_module.sys, "platform", "linux")
    monkeypatch.setattr(microphone_module, "_av_foundation", lambda: pytest.fail("imported off a Mac"))
    assert microphone_module.mac_permission() is None
    assert microphone_module.ask_mac_permission(lambda allowed: None) is False
    assert caplog.text == ""

    # On a Mac whose PyObjC has no AVFoundation, it can't be asked either.
    def missing():
        raise ImportError("No module named 'AVFoundation'")

    monkeypatch.setattr(microphone_module.sys, "platform", "darwin")
    monkeypatch.setattr(microphone_module, "_av_foundation", missing)
    assert microphone_module.mac_permission() is None
    assert microphone_module.ask_mac_permission(lambda allowed: None) is False


def test_asking_a_mac_for_the_microphone_passes_on_his_answer():
    av = av_foundation(0)
    answers = []
    assert microphone_module.ask_mac_permission(answers.append, av) is True
    assert av.AVCaptureDevice.asked == [("request", "soun")]
    # Nothing until he answers macOS's prompt, then a plain yes or no, whatever PyObjC hands over.
    assert answers == []
    av.AVCaptureDevice.handler(1)
    av.AVCaptureDevice.handler(0)
    assert answers == [True, False]


def test_a_read_can_be_given_up_while_the_microphone_gives_nothing(streams):
    # With no microphone a read waited for ever, and so did whatever was reading.
    microphone = Microphone(sample_rate=RATE, stall_timeout=60)
    streams[0].feed(range(480))
    reader = microphone.listen(start=0)
    asked = []

    def until():
        asked.append(microphone.silent_for)
        return len(asked) == 2

    began = time.monotonic()
    assert reader.read(960, until=until) is None
    # Asked each quarter of a second it waits, and given up as soon as it says so.
    assert len(asked) == 2 and 0.4 < time.monotonic() - began < 2
    # Its place is as it was: what comes later is read from there.
    assert reader.position == 0
    streams[0].feed(range(480, 960))
    assert list(reader.read(960, until=lambda: True)) == list(range(960))
    microphone.close()


def test_audio_already_heard_is_read_without_asking_whether_to_give_up(streams):
    microphone = Microphone(sample_rate=RATE)
    streams[0].feed(range(480))
    reader = microphone.listen(start=0)
    assert list(reader.read(480, until=lambda: pytest.fail("asked with the audio there"))) == list(range(480))
    microphone.close()


def test_the_microphone_says_how_long_it_has_given_nothing(streams, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(microphone_module.time, "monotonic", lambda: now[0])
    microphone = Microphone(sample_rate=RATE, always_open=False)
    # Opened for a recording: counted from then, not from when it was made.
    now[0] = 500.0
    microphone.hold()
    now[0] = 503.0
    assert microphone.silent_for == 3.0
    streams[0].feed(range(480))
    now[0] = 503.5
    assert microphone.silent_for == 0.5
    # One which couldn't be opened at all counts from when it was to be.
    microphone.release()
    FakeInputStream.failures = 1
    now[0] = 600.0
    microphone.hold()
    now[0] = 604.0
    assert microphone.silent_for == 4.0
    microphone.release()


def test_a_microphone_slow_to_open_is_counted_as_silent_only_from_when_it_has_opened(streams, monkeypatch):
    # A headset changing over to its microphone can take seconds to open, which is not seconds
    # of an open microphone giving nothing: counted from before, it was given up on too soon.
    now = [100.0]
    monkeypatch.setattr(microphone_module.time, "monotonic", lambda: now[0])
    microphone = Microphone(sample_rate=RATE, always_open=False)
    opening = microphone._open

    def slow_to_open():
        now[0] += 2.5
        return opening()

    microphone._open = slow_to_open
    now[0] = 700.0
    microphone.hold()
    assert now[0] == 702.5 and microphone.silent_for == 0.0
    now[0] = 703.5
    assert microphone.silent_for == 1.0
    # A stream opened afresh because it went quiet is no new start: the count runs on.
    microphone._open = opening
    microphone._recover()
    now[0] = 705.5
    assert microphone.silent_for == 3.0
    microphone.release()
