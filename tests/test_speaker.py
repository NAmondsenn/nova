"""
Speaker Test
Checks the one output stream every sound goes through - mixing, stopping part way,
silencing a kind of sound while the user talks, and not hanging on a dead speaker -
using a fake in place of the real output stream, so nothing is played. Needs numpy
and soxr installed (as they are on the Pi), and is skipped anywhere they aren't.
"""

import time
from types import SimpleNamespace

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("soxr")

from voice_assistant import speaker as speaker_module
from voice_assistant.echo import PlayedAudio
from voice_assistant.speaker import Speaker

RATE = 48000


class FakeOutputStream:
    """
    Stands in for sounddevice.OutputStream. Plays nothing by itself - the test asks
    for audio through pull(), just as PortAudio calls back when it needs more.
    """

    opened = []
    # How many of the next attempts to open a stream should fail.
    failures = 0

    def __init__(self, callback, **settings):
        if FakeOutputStream.failures:
            FakeOutputStream.failures -= 1
            raise OSError("No such device")
        self.callback = callback
        self.settings = settings
        self.latency = 0.05
        self.closed = False
        FakeOutputStream.opened.append(self)

    def start(self):
        pass

    def close(self, ignore_errors=False):
        self.closed = True

    def pull(self, frames=480, both=False):
        """What the speaker would be given next - the left side, or both."""
        out = np.zeros((frames, self.settings["channels"]), dtype=np.float32)
        self.callback(out, frames, None, None)
        return out if both else out[:, 0]


@pytest.fixture
def streams(monkeypatch):
    FakeOutputStream.opened = []
    FakeOutputStream.failures = 0
    monkeypatch.setattr(speaker_module.sd, "OutputStream", FakeOutputStream)
    return FakeOutputStream.opened


def test_a_sound_is_played_at_its_volume(streams):
    speaker = Speaker(sample_rate=RATE)
    playback = speaker.play(np.full(480, 0.5), volume=0.5)

    assert np.allclose(streams[0].pull(), 0.25)
    assert playback.wait(timeout=1)
    assert not np.any(streams[0].pull())


def pulled(stream, total, frames=480):
    """Everything the speaker is given for so many samples, in buffers of its own size."""
    return np.concatenate([stream.pull(frames) for _ in range(total // frames)])


def test_a_fade_ramps_without_a_jump(streams):
    # A volume which jumps clicks, so the dip when the user talks over a reply is a ramp.
    # 0.05 s is 2400 samples, five buffers, so this also crosses the callback's boundaries.
    speaker = Speaker(sample_rate=RATE)
    playback = speaker.play(np.ones(RATE))
    playback.fade_to(0.3, 0.05)
    fade = round(0.05 * RATE)

    # In buffers which don't divide the fade, so it ends part way through one.
    out = pulled(streams[0], 4500, frames=500)

    assert out[0] == pytest.approx(1.0)
    assert np.all(np.diff(out[:fade + 1]) <= 1e-6)
    assert np.max(np.abs(np.diff(out))) <= 0.7 / fade + 1e-5
    # It is on the target after exactly the fade's samples, and stays there.
    assert out[fade] == pytest.approx(0.3, abs=1e-6)
    assert out[fade - 1] > 0.3 + 0.5 / fade
    assert np.allclose(out[fade:], 0.3, atol=1e-6)
    assert playback.volume == 0.3


def test_a_fade_back_up_returns_to_the_first_volume(streams):
    speaker = Speaker(sample_rate=RATE)
    playback = speaker.play(np.ones(RATE))
    playback.fade_to(0.3, 0.05)
    pulled(streams[0], 4800)

    playback.fade_to(1.0, 0.05)
    out = pulled(streams[0], 4800)

    assert out[0] == pytest.approx(0.3, abs=1e-6)
    assert np.all(np.diff(out) >= -1e-6)
    assert np.max(np.abs(np.diff(out))) <= 0.7 / 2400 + 1e-5
    assert np.all(out[2400:] == 1.0)
    assert playback.volume == 1.0


def test_a_fade_which_is_changed_part_way_starts_from_where_it_has_got_to(streams):
    speaker = Speaker(sample_rate=RATE)
    playback = speaker.play(np.ones(RATE))
    playback.fade_to(0.0, 0.1)
    first = pulled(streams[0], 2400)
    assert first[-1] == pytest.approx(0.5, abs=1e-3)

    playback.fade_to(1.0, 0.05)
    second = pulled(streams[0], 4800)

    # The next sample carries on, a step on from the last one, rather than going back to the start.
    assert second[0] == pytest.approx(0.5, abs=1e-6)
    assert abs(second[0] - first[-1]) <= 1 / 4800 + 1e-6
    assert np.all(np.diff(second) >= -1e-6)
    assert np.all(second[2400:] == 1.0)


def test_setting_the_volume_during_a_fade_jumps_and_ends_it(streams):
    speaker = Speaker(sample_rate=RATE)
    playback = speaker.play(np.ones(RATE))
    playback.fade_to(0.0, 0.1)
    pulled(streams[0], 960)

    playback.volume = 0.8

    assert np.allclose(pulled(streams[0], 4800), 0.8)
    assert playback.volume == 0.8


def test_a_fade_of_no_time_is_a_jump(streams):
    speaker = Speaker(sample_rate=RATE)
    playback = speaker.play(np.ones(RATE))
    playback.fade_to(0.4, 0)
    assert np.allclose(streams[0].pull(480), 0.4)
    playback.fade_to(0.9, -1)
    assert np.allclose(streams[0].pull(480), 0.9)


def test_a_fade_is_heard_by_the_echo_canceller_as_it_is_played(streams):
    # What the microphone hears is the faded sound, so that is what it has to take out.
    class Reference:
        def __init__(self):
            self.heard = []

        def played(self, samples, when):
            self.heard.append(samples.copy())

        def opened(self):
            pass

    reference = Reference()
    speaker = Speaker(sample_rate=RATE, echo_reference=reference)
    playback = speaker.play(np.ones(RATE))
    playback.fade_to(0.3, 0.05)

    out = pulled(streams[0], 4800)

    assert np.allclose(np.concatenate(reference.heard), out)
    assert reference.heard[-1][-1] == pytest.approx(0.3, abs=1e-6)


def test_a_fade_reaches_stereo_music_too(streams):
    speaker = Speaker(sample_rate=RATE)
    playback = speaker.play(np.ones((RATE, 2), dtype=np.float32))
    playback.fade_to(0.5, 0.01)
    out = np.concatenate([streams[0].pull(480, both=True) for _ in range(2)])
    assert out.shape == (960, 2) and np.array_equal(out[:, 0], out[:, 1])
    assert out[0, 0] == pytest.approx(1.0) and np.allclose(out[480:], 0.5, atol=1e-6)


def test_sounds_playing_together_are_mixed(streams):
    speaker = Speaker(sample_rate=RATE)
    speaker.play(np.full(480, 0.25))
    speaker.play(np.full(480, 0.5))
    assert np.allclose(streams[0].pull(), 0.75)


def test_a_stopped_sound_goes_quiet_straight_away(streams):
    # Saying "stop" to an alarm used to wait for its 34 second sound to finish.
    speaker = Speaker(sample_rate=RATE)
    playback = speaker.play(np.full(RATE * 34, 0.5), kind="announcement")
    streams[0].pull()

    started = time.monotonic()
    playback.stop()
    assert playback.wait() and time.monotonic() - started < 0.1
    assert not np.any(streams[0].pull())


def test_a_silenced_kind_is_stopped_and_refused_until_allowed(streams):
    # The wake word silences timers and alarms while the user talks, so the next
    # round can't start in the gap.
    speaker = Speaker(sample_rate=RATE)
    ringing = speaker.play(np.full(RATE, 0.5), kind="announcement")
    speaker.silence("announcement")

    assert ringing.done
    assert speaker.play(np.full(RATE, 0.5), kind="announcement").done
    reply = speaker.play(np.full(480, 0.5), kind="reply")
    assert np.allclose(streams[0].pull(), 0.5) and reply.wait(timeout=1)

    speaker.allow("announcement")
    assert not speaker.play(np.full(RATE, 0.5), kind="announcement").done


def test_waiting_on_a_speaker_that_has_died_doesnt_wait_forever(streams, monkeypatch):
    monkeypatch.setattr(speaker_module, "STALL_SECONDS", 0.05)
    speaker = Speaker(sample_rate=RATE)
    playback = speaker.play(np.full(480, 0.5))

    started = time.monotonic()
    assert playback.wait()
    assert time.monotonic() - started < 1


def test_a_speaker_which_stopped_taking_audio_is_reopened(streams, monkeypatch):
    speaker = Speaker(sample_rate=RATE)
    speaker._last_callback -= speaker_module.STALL_SECONDS + 1

    speaker.play(np.full(480, 0.5))
    assert len(streams) == 2
    assert np.allclose(streams[1].pull(), 0.5)


def test_the_echo_canceller_is_told_each_time_the_speaker_is_opened(streams):
    # Headphones switched off part way through a conversation: the sound goes to a loudspeaker as the stream is
    # reopened, and what the canceller found of the headphones no longer holds.
    played = PlayedAudio(speaker_rate=RATE)
    speaker = Speaker(sample_rate=RATE, echo_reference=played)
    assert played.opens == 1
    speaker._last_callback -= speaker_module.STALL_SECONDS + 1
    speaker.play(np.full(480, 0.5))
    assert len(streams) == 2 and played.opens == 2


def test_without_a_speaker_a_sound_finishes_straight_away(streams):
    FakeOutputStream.failures = 2
    speaker = Speaker(sample_rate=RATE)
    assert speaker.play(np.full(RATE, 0.5)).done


def test_sound_files_are_resampled_and_kept_once_loaded(streams, tmp_path, monkeypatch):
    soundfile = pytest.importorskip("soundfile")
    path = str(tmp_path / "beep.wav")
    soundfile.write(path, np.full(22050, 0.5, dtype=np.float32), 22050)
    speaker = Speaker(sample_rate=RATE)

    playback = speaker.play_file(path)
    assert abs(playback.duration - 1) < 0.01

    reads = []
    monkeypatch.setattr(speaker_module.sf, "read", lambda *args, **kwargs: reads.append(args))
    speaker.play_file(path)
    assert reads == []


def test_a_missing_sound_file_plays_nothing(streams, tmp_path):
    assert Speaker(sample_rate=RATE).play_file(str(tmp_path / "missing.wav")) is None


def test_part_of_a_sound_file_can_be_played_as_if_it_looped(streams):
    # An alarm's bursts carry on through its sound, wrapping round at the end.
    speaker = Speaker(sample_rate=RATE)
    sound = np.arange(RATE * 2, dtype=np.float32)
    assert list(speaker._section(sound, 0.5, 0.25)) == list(sound[RATE // 2:RATE // 2 + RATE // 4])
    wrapped = speaker._section(sound, 1.75, 0.5)
    assert list(wrapped) == list(sound[RATE * 7 // 4:]) + list(sound[:RATE // 4])
    assert list(speaker._section(sound, 2.5, None)) == list(sound[RATE // 2:])


def test_a_streamed_sound_plays_each_piece_as_it_arrives(streams):
    # A reply used to be synthesised whole, and written to the SD card, before any
    # of it played.
    import queue
    arriving = queue.Queue()

    def pieces():
        while (piece := arriving.get()) is not None:
            yield piece

    speaker = Speaker(sample_rate=RATE)
    playback = speaker.play_stream(pieces())
    assert not np.any(streams[0].pull())

    arriving.put(np.full(480, 0.5, dtype=np.float32))
    time.sleep(0.05)
    assert np.allclose(streams[0].pull(), 0.5)
    # Catching up with what's arrived so far isn't the end of it.
    assert not np.any(streams[0].pull()) and not playback.done

    arriving.put(np.full(480, 0.25, dtype=np.float32))
    arriving.put(None)
    time.sleep(0.05)
    assert np.allclose(streams[0].pull(), 0.25)
    streams[0].pull()
    assert playback.wait(timeout=1)


def test_stopping_a_streamed_sound_stops_whatever_is_making_it(streams):
    closed = []

    def pieces():
        try:
            while True:
                yield np.full(480, 0.5, dtype=np.float32)
                time.sleep(0.01)
        finally:
            closed.append(True)

    speaker = Speaker(sample_rate=RATE)
    playback = speaker.play_stream(pieces())
    time.sleep(0.05)
    playback.stop()
    time.sleep(0.05)
    assert closed == [True]


def test_a_silenced_streamed_sound_never_starts_its_source(streams):
    started = []

    def pieces():
        started.append(True)
        yield np.full(480, 0.5, dtype=np.float32)

    speaker = Speaker(sample_rate=RATE)
    speaker.silence("announcement")
    assert speaker.play_stream(pieces(), kind="announcement").wait(timeout=1)
    assert started == []


def test_a_streamed_sound_is_resampled_without_gaps(streams):
    # Resampling each piece on its own would leave a click at every join.
    speaker = Speaker(sample_rate=RATE)
    playback = speaker.play_stream(iter([np.full(2205, 0.5, dtype=np.float32)] * 10), sample_rate=22050)
    while playback.streaming:
        time.sleep(0.01)

    assert abs(playback.duration - 1) < 0.01
    middle = np.concatenate(playback._take(RATE))[1000:-1000]
    assert np.allclose(middle, 0.5, atol=0.01)


def test_mono_sounds_play_on_both_sides_and_stereo_keeps_its_sides(streams):
    speaker = Speaker(sample_rate=RATE)
    speaker.play(np.full(480, 0.5))
    assert np.allclose(streams[0].pull(both=True), 0.5)

    stereo = np.column_stack([np.full(480, 0.25), np.full(480, -0.25)]).astype(np.float32)
    speaker.play_stream(iter([stereo]))
    time.sleep(0.05)
    out = streams[0].pull(both=True)
    assert np.allclose(out[:, 0], 0.25) and np.allclose(out[:, 1], -0.25)


def test_a_paused_sound_keeps_its_place(streams):
    speaker = Speaker(sample_rate=RATE)
    playback = speaker.play(np.arange(960, dtype=np.float32) / 1000)
    first = streams[0].pull()
    playback.paused = True
    assert not np.any(streams[0].pull()) and not playback.done
    playback.paused = False
    assert np.allclose(streams[0].pull(), np.arange(480, 960) / 1000)
    assert np.allclose(first, np.arange(480) / 1000)


def test_a_long_stream_is_only_read_a_little_ahead(streams):
    # A song decoded all at once would be a hundred megabytes in memory.
    read = []

    def pieces():
        for n in range(100):
            read.append(n)
            yield np.zeros(RATE // 10, dtype=np.float32)

    speaker = Speaker(sample_rate=RATE)
    playback = speaker.play_stream(pieces(), most_ahead=0.5)
    time.sleep(0.2)
    assert len(read) <= 8
    streams[0].pull(RATE // 2)
    time.sleep(0.2)
    assert 8 < len(read) <= 14
    playback.stop()


def test_the_times_it_ran_dry_are_counted(streams):
    # Running dry crackles, and is otherwise invisible - see dropouts.py.
    speaker = Speaker(sample_rate=RATE)
    out = np.zeros((480, 2), dtype=np.float32)
    streams[0].callback(out, 480, None, SimpleNamespace(output_underflow=True))
    streams[0].callback(out, 480, None, SimpleNamespace(output_underflow=False))
    assert speaker.ran_dry.total == 1


def test_it_says_whether_its_own_sound_has_been_heard_lately(streams):
    # So the wake word can tell the microphone may be hearing Nova as well as the user.
    speaker = Speaker(sample_rate=RATE)
    assert not speaker.sounded_within(60)
    streams[0].pull()
    # Asked for audio with nothing to play.
    assert not speaker.sounded_within(60)

    speaker.play(np.full(480, 0.5))
    streams[0].pull()
    # Still coming out of the speaker: the stream holds 50ms ahead, and the block is 10ms.
    assert speaker.sounded_within(0)
    time.sleep(0.1)
    assert not speaker.sounded_within(0)
    assert speaker.sounded_within(5)


def wait_for(condition, timeout=2.0):
    """Waits for something another thread is doing to happen."""
    give_up_at = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < give_up_at, "timed out waiting"
        time.sleep(0.005)


def test_an_on_demand_speaker_closes_when_quiet(streams):
    # The PC's: an open stream keeps Windows from going to sleep.
    speaker = Speaker(sample_rate=RATE, always_open=False)
    assert streams == []

    playback = speaker.play(np.full(480, 0.5))
    assert len(streams) == 1
    assert np.allclose(streams[0].pull(), 0.5)
    assert playback.wait(timeout=1)
    streams[0].pull()
    assert speaker._stream is streams[0]

    # The clock moved on, as if IDLE_CLOSE_SECONDS had passed with nothing to play.
    speaker._quiet_since -= speaker_module.IDLE_CLOSE_SECONDS
    streams[0].pull()
    wait_for(lambda: streams[0].closed)

    speaker.play(np.full(480, 0.25))
    assert len(streams) == 2
    assert np.allclose(streams[1].pull(), 0.25)


def test_a_held_speaker_stays_open_when_quiet_until_released(streams):
    # For a conversation at the PC, which needs the speaker open beside its microphone.
    speaker = Speaker(sample_rate=RATE, always_open=False)
    speaker.hold()
    assert len(streams) == 1

    speaker._quiet_since -= speaker_module.IDLE_CLOSE_SECONDS
    streams[0].pull()
    assert speaker._stream is streams[0] and not streams[0].closed

    # Not closed at once, so the last words of the conversation, said as it ends, aren't cut off...
    speaker.release()
    streams[0].pull()
    assert not streams[0].closed
    # ...but once it has been quiet as long as it is for any sound.
    speaker._quiet_since -= speaker_module.IDLE_CLOSE_SECONDS
    streams[0].pull()
    wait_for(lambda: streams[0].closed)


def test_two_holds_need_two_releases(streams):
    speaker = Speaker(sample_rate=RATE, always_open=False)
    speaker.hold()
    speaker.hold()
    speaker.release()
    speaker._quiet_since -= speaker_module.IDLE_CLOSE_SECONDS
    streams[0].pull()
    assert not streams[0].closed
    speaker.release()
    speaker._quiet_since -= speaker_module.IDLE_CLOSE_SECONDS
    streams[0].pull()
    wait_for(lambda: streams[0].closed)


def test_holding_the_pis_speaker_does_nothing(streams):
    speaker = Speaker(sample_rate=RATE)
    speaker.hold()
    speaker.release()
    assert len(streams) == 1 and speaker._holds == 0


def test_the_pis_speaker_stays_open_when_quiet(streams):
    speaker = Speaker(sample_rate=RATE)
    speaker._quiet_since -= 3600
    streams[0].pull()
    assert speaker._stream is streams[0] and not streams[0].closed


def test_paused_music_lets_the_speaker_close(streams):
    # Music he paused at the PC mustn't keep it awake.
    speaker = Speaker(sample_rate=RATE, always_open=False)
    music = speaker.play_stream(iter([np.arange(960, dtype=np.float32) / 1000]), kind="music")
    wait_for(lambda: not music.streaming)
    first = streams[0].pull()
    music.paused = True
    streams[0].pull()
    assert speaker._stream is streams[0]

    speaker._quiet_since -= speaker_module.IDLE_CLOSE_SECONDS
    streams[0].pull()
    wait_for(lambda: streams[0].closed)
    assert not music.done

    music.paused = False
    assert len(streams) == 2
    assert np.allclose(streams[1].pull(), np.arange(480, 960) / 1000)
    assert np.allclose(first, np.arange(480) / 1000)
    assert music.wait(timeout=1)


def test_a_paused_sound_isnt_heard(streams):
    speaker = Speaker(sample_rate=RATE)
    playback = speaker.play(np.full(960, 0.5))
    playback.paused = True
    streams[0].pull()
    assert not speaker.sounded_within(60)
