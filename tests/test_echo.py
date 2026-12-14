"""
Echo Test
Checks what the assistant plays is lined up with what the microphone hears, and
taken back out of it. The tests which use speexdsp itself only run where it's
installed, as it is on the Pi; the rest run anywhere numpy and soxr are.
"""

import logging
from collections import deque

import numpy as np
import pytest

pytest.importorskip("soxr")

from voice_assistant import echo as echo_module
from voice_assistant.echo import (RATE, EchoCanceller, PlayedAudio, Samples, Speex, library_path, make_echo_canceller,
                                  measure_delay)

try:
    Speex()
    HAVE_SPEEX = True
except OSError:
    HAVE_SPEEX = False
needs_speex = pytest.mark.skipif(not HAVE_SPEEX, reason="needs speexdsp, as on the Pi")


def _music(seconds, seed=0):
    """Something music-like to play: noise shaped towards the low end, with gaps."""
    rng = np.random.default_rng(seed)
    noise = rng.normal(0, 1, int(seconds * RATE))
    shaped = np.convolve(noise, np.ones(8) / 8, mode="same")
    envelope = 0.5 + 0.5 * np.sin(np.arange(len(noise)) / RATE * 2 * np.pi * 2)
    return (shaped * envelope * 6000).astype(np.int16)


def _echo_of(played, delay, gain=0.4, seed=1):
    """What a microphone hears of something played: later, quieter, a little reverb, some noise."""
    heard = np.zeros(len(played), dtype=np.float64)
    heard[delay:] += gain * played[:len(played) - delay]
    heard[delay + 120:] += 0.15 * played[:len(played) - delay - 120]
    heard += np.random.default_rng(seed).normal(0, 30, len(played))
    return np.clip(heard, -32768, 32767).astype(np.int16)


# Keeping what was played and heard

def test_samples_are_read_back_by_position_with_silence_either_side():
    samples = Samples(seconds=0.01)
    samples.add(np.arange(1, 101, dtype=np.int16), start_time=None)
    samples.add(np.arange(101, 201, dtype=np.int16), start_time=None)
    # Only the last 160 are kept.
    assert list(samples.read(150, 10)) == list(range(151, 161))
    assert list(samples.read(195, 10)) == [196, 197, 198, 199, 200, 0, 0, 0, 0, 0]
    assert not np.any(samples.read(0, 10))


def test_each_streams_clock_is_fitted_to_its_timestamps():
    # The Pi's microphone ran 2,876 parts per million fast, with jittery timestamps.
    samples = Samples()
    rng = np.random.default_rng(0)
    for block in range(80):
        heard_at = 500.0 + block * 2000 / (RATE * 1.002876) + rng.normal(0, 0.0017)
        samples.add(np.zeros(2000, dtype=np.int16), heard_at)
    samples.fit_clock()
    assert samples.clock[1] == pytest.approx(RATE * 1.002876, rel=2e-4)
    assert samples.position_at(samples.time_at(80000)) == pytest.approx(80000)


def test_a_reopened_stream_starts_its_clock_again():
    samples = Samples()
    for block in range(60):
        samples.add(np.zeros(2000, dtype=np.int16), 10.0 + block * 0.125)
    samples.fit_clock()
    samples.add(np.zeros(2000, dtype=np.int16), 25.0)
    assert samples.clock is None and len(samples._anchors) == 1


def test_samples_can_be_read_between_positions():
    samples = Samples()
    samples.add(np.array([0, 100, 200, 300], dtype=np.int16), None)
    assert list(samples.read_at(np.array([0.5, 1.25, 2.0]))) == [50.0, 125.0, 200.0]


# Measuring the gap

@pytest.mark.parametrize("delay", [0, 880, 2320, 6000])
def test_the_gap_between_playing_and_hearing_is_measured(delay):
    # On the Pi it was 55ms one run and 145ms the next.
    most = int(0.4 * RATE)
    played = _music(2.0)
    heard = _echo_of(played, delay)
    count = int(1.5 * RATE)
    assert measure_delay(heard[-count:], played[len(played) - count - most:], most) == delay


def test_silence_isnt_measured():
    most = int(0.4 * RATE)
    assert measure_delay(np.zeros(1000, dtype=np.int16), np.zeros(1000 + most, dtype=np.int16), most) is None


def test_nothing_in_common_isnt_measured():
    most = int(0.4 * RATE)
    assert measure_delay(_music(1.0, seed=5), _music(1.4, seed=6), most) is None


def test_a_microphone_giving_no_sound_at_all_isnt_measured():
    # Muted by its own button, it gives nothing but zeros - which nothing stood out in, and which
    # were taken for the speaker heard 400ms later.
    most = int(0.4 * RATE)
    assert measure_delay(np.zeros(int(1.5 * RATE), dtype=np.int16), _music(1.9), most) is None


class FakeSpeex:
    """Stands in for speexdsp, taking out exactly what it's given, so lining up shows."""

    frame = 256

    def __init__(self):
        self.resets = 0

    def cancel(self, heard, played):
        return (heard.astype(np.int32) - played).clip(-32768, 32767).astype(np.int16)

    def reset(self):
        self.resets += 1


def _canceller(monkeypatch, speex, engaged=True):
    monkeypatch.setattr(echo_module.threading, "Thread", lambda **kwargs: type("T", (), {"start": lambda self: None})())
    if isinstance(speex, FakeSpeex):
        # The stand-in takes out exactly what it's given, sample for sample, so a
        # margin for an adaptive filter to absorb would only throw it out.
        monkeypatch.setattr(echo_module, "MARGIN", 0)
    return EchoCanceller(PlayedAudio(speaker_rate=RATE), speex=speex, engaged=engaged)


def _play_and_hear(canceller, played, delay, heard_rate=RATE, block=2000):
    """
    Plays something through the canceller's speaker, and has its microphone hear it
    `delay` samples later through a clock running at `heard_rate`. Returns what was
    passed on.
    """
    heard_clock = np.arange(len(played)) / heard_rate
    played_clock = np.arange(len(played)) / RATE
    echo_of_played = np.interp(heard_clock - delay / RATE, played_clock, played.astype(np.float64), left=0)
    heard = echo_of_played.astype(np.int16)
    out = []
    for start in range(0, len(played), block):
        canceller.played.played(played[start:start + block].astype(np.float32) / 32767, 100.0 + start / RATE)
        out.append(canceller.process(heard[start:start + block], 100.0 + start / heard_rate))
        if start and start % (RATE // 2) == 0:
            canceller.played.fit_clock()
            canceller.heard.fit_clock()
            if start % (2 * RATE) == 0:
                canceller.measure()
    return heard, np.concatenate(out)


def test_what_was_played_is_lined_up_and_taken_out(monkeypatch):
    canceller = _canceller(monkeypatch, FakeSpeex())
    played = _music(16.0)
    heard, out = _play_and_hear(canceller, played, delay=2000)
    # Before it's lined up, nothing is taken out.
    assert np.array_equal(out[:RATE], heard[:RATE])
    assert canceller.delay is not None and abs(canceller.delay - 2000) < 40
    last = slice(-2 * RATE, -RATE)
    assert np.sqrt(np.mean(out[last].astype(np.float64) ** 2)) < 0.1 * np.sqrt(np.mean(heard[last].astype(np.float64) ** 2))


def test_a_microphone_on_a_faster_clock_is_followed(monkeypatch):
    # The two drift apart by 46 samples a second - in under a second, more than a
    # canceller can follow by itself.
    canceller = _canceller(monkeypatch, FakeSpeex())
    played = _music(16.0)
    heard, out = _play_and_hear(canceller, played, delay=2000, heard_rate=RATE * 1.002876)
    last = slice(-2 * RATE, -RATE)
    assert np.sqrt(np.mean(out[last].astype(np.float64) ** 2)) < 0.15 * np.sqrt(np.mean(heard[last].astype(np.float64) ** 2))


def test_the_gap_is_the_middle_of_measurements_which_agree(monkeypatch):
    # On the Pi, measurements a couple of seconds apart differed by a few milliseconds.
    canceller = _canceller(monkeypatch, FakeSpeex())
    found = iter([1650, 3000, 1610, 1700, 1500, 1648])
    monkeypatch.setattr(echo_module, "measure_delay", lambda *args: next(found))
    monkeypatch.setattr(canceller, "_played_positions", lambda *args: np.zeros(10))
    for _ in range(3):
        canceller.measure()
    assert canceller.delay is None
    canceller.measure()
    # The middle of 1650, 3000, 1610 and 1700, three of which agree.
    assert canceller.delay == 1675 - echo_module.MARGIN
    # A stray measurement doesn't move it, nor do small changes.
    canceller.measure()
    canceller.measure()
    assert canceller.delay == 1675 - echo_module.MARGIN


def test_without_speexdsp_the_microphone_is_left_alone(make_config, monkeypatch):
    def missing(*args, **kwargs):
        raise OSError("libspeexdsp.so.1: cannot open shared object file")

    monkeypatch.setattr(echo_module, "Speex", missing)
    assert make_echo_canceller(make_config(audio={"echo_cancellation": True}), 48000) is None
    assert make_echo_canceller(make_config(audio={"echo_cancellation": False}), 48000) is None


def test_a_speexdsp_without_a_function_nova_uses_leaves_the_microphone_alone_too(make_config, monkeypatch, caplog):
    # Another build or version of the library loads, then lacks a function: that stopped the
    # satellite starting, as only a library which wouldn't load was caught. The C library stands
    # in for it - it loads, and has none of speexdsp's functions.
    import ctypes.util
    monkeypatch.setattr(echo_module, "library_path", lambda: ctypes.util.find_library("c"))
    monkeypatch.setattr(echo_module, "_on_windows", lambda: False)
    monkeypatch.setattr(echo_module.sys, "platform", "linux")
    with caplog.at_level(logging.WARNING, logger=echo_module.__name__):
        assert make_echo_canceller(make_config(audio={"echo_cancellation": True}), 48000) is None
    assert "speexdsp here doesn't have everything Nova uses" in caplog.text
    assert "run 'sudo apt install --reinstall libspeexdsp1', then restart Nova" in caplog.text


@pytest.mark.parametrize("platform, windows, told", [
    ("linux", False, "To put it right, run 'sudo apt install libspeexdsp1', then restart Nova."),
    ("win32", True, "To put it right, install Nova again, which puts it back."),
    ("darwin", False, "To put it right, install Nova again, which puts it back."),
])
def test_a_missing_speexdsp_says_what_to_do_on_each_kind_of_machine(make_config, monkeypatch, caplog, platform,
                                                                   windows, told):
    # It said only that music would be harder to talk over.
    def missing(*args, **kwargs):
        raise OSError("libspeexdsp.so.1: cannot open shared object file")

    monkeypatch.setattr(echo_module, "Speex", missing)
    monkeypatch.setattr(echo_module, "_on_windows", lambda: windows)
    monkeypatch.setattr(echo_module.sys, "platform", platform)
    with caplog.at_level(logging.WARNING, logger=echo_module.__name__):
        assert make_echo_canceller(make_config(audio={"echo_cancellation": True}), 48000) is None
    # Its own logger's lines only: caplog catches every thread's, another test's left running included.
    [record] = [record for record in caplog.records if record.name == echo_module.__name__]
    assert record.getMessage() == ("No echo cancelling - speexdsp isn't installed (libspeexdsp.so.1: cannot open "
                                   "shared object file). Music the assistant plays will be harder to talk over. "
                                   + told)


# What the end of a satellite leaves. soxr is built with nanobind, which prints "nanobind: leaked
# ..." - about fifteen lines, after "Shut down cleanly", read as a crash - for each of soxr's
# resamplers still held as Python ends; and the satellite's threads which outlive its main one
# hold much of it to the very end.
ENDS_AS_THE_SATELLITE_DOES = """
import threading, time
import numpy as np
from voice_assistant.echo import EchoCanceller, PlayedAudio

class Quiet:
    # Stands in for speexdsp, which isn't what this is about.
    frame = 160
    def cancel(self, heard, played):
        return heard
    def reset(self):
        pass

played = PlayedAudio(48000)
played.played(np.zeros(4800, dtype=np.float32), None)
echo = EchoCanceller(played, speex=Quiet())
# One of the threads which outlive the main one, holding it as the satellite's do.
threading.Thread(target=lambda held: time.sleep(3600), args=(echo,), daemon=True).start()
echo.close()
"""


def test_an_echo_canceller_closed_as_a_satellite_ends_leaves_nothing_reported_as_leaked():
    import subprocess
    import sys
    from pathlib import Path

    done = subprocess.run([sys.executable, "-c", ENDS_AS_THE_SATELLITE_DOES], cwd=Path(__file__).parent.parent,
                          capture_output=True, text=True, timeout=120)

    assert done.returncode == 0, done.stderr[-500:]
    assert "nanobind" not in done.stderr, done.stderr[-500:]


def test_what_is_played_after_the_echo_canceller_is_closed_is_left_alone():
    # The speaker's last block can come after, should its device be slow to close.
    played = PlayedAudio(48000)
    played.close()
    played.played(np.zeros(4800, dtype=np.float32), None)
    assert played.total == 0


def test_ready_only_once_the_gap_is_agreed(monkeypatch):
    canceller = _canceller(monkeypatch, FakeSpeex())
    assert not canceller.ready
    _play_and_hear(canceller, _music(16.0), delay=2000)
    assert canceller.ready
    resets = canceller.speex.resets
    # Devices opened afresh are lined up afresh, from nothing.
    canceller.reset()
    assert not canceller.ready and canceller.delay is None and not canceller._measured
    assert canceller.speex.resets == resets + 1


def _play_unheard(canceller, played, block=2000):
    """Plays something through the canceller's speaker which its microphone hears nothing of, as through headphones."""
    # A room's own hiss, as a microphone is never wholly silent.
    silence = np.random.default_rng(7).normal(0, 20, len(played)).astype(np.int16)
    for start in range(0, len(played), block):
        canceller.played.played(played[start:start + block].astype(np.float32) / 32767, 100.0 + start / RATE)
        canceller.process(silence[start:start + block], 100.0 + start / RATE)
        if start and start % (RATE // 2) == 0:
            canceller.played.fit_clock()
            canceller.heard.fit_clock()
            if start % (2 * RATE) == 0:
                canceller.measure()


def test_ready_once_the_microphone_plainly_doesnt_hear_the_speaker(monkeypatch):
    canceller = _canceller(monkeypatch, FakeSpeex())
    # Headphones: something loud is played and nothing of it is heard, so no gap is ever found.
    assert not canceller.ready
    _play_unheard(canceller, _music(16.0))
    assert canceller.unheard and canceller.ready and canceller.delay is None
    # Found once, it needn't be found again each time the devices are opened.
    canceller.reset()
    assert canceller.ready


def test_silence_played_isnt_taken_for_a_speaker_which_isnt_heard(monkeypatch):
    canceller = _canceller(monkeypatch, FakeSpeex())
    _play_unheard(canceller, np.zeros(16 * RATE, dtype=np.int16))
    assert not canceller.unheard and not canceller.ready and not canceller._unmatched


def test_a_speaker_heard_after_all_is_lined_up_before_its_ready_again(monkeypatch):
    canceller = _canceller(monkeypatch, FakeSpeex())
    _play_unheard(canceller, _music(16.0))
    assert canceller.unheard and canceller.ready
    canceller.reset()
    # Headphones swapped for a loudspeaker: the first match says so, and the gap is waited for.
    monkeypatch.setattr(echo_module, "measure_delay", lambda *args: 1650)
    monkeypatch.setattr(canceller, "_played_positions", lambda *args: np.zeros(10))
    canceller.measure()
    assert not canceller.unheard and not canceller.ready
    canceller.measure()
    canceller.measure()
    assert canceller.ready and canceller.delay is not None


def _measuring(monkeypatch, canceller, found):
    """
    Has the canceller's next measurements, of something loud, find these gaps in turn - None for no match -
    in a microphone which hears the room's hiss.
    """
    canceller.heard.add(np.random.default_rng(3).normal(0, 20, 2 * RATE).astype(np.int16), None)
    found = iter(found)
    monkeypatch.setattr(echo_module, "measure_delay", lambda *args: next(found))
    monkeypatch.setattr(echo_module, "QUIETEST_TO_MEASURE", 0)
    monkeypatch.setattr(canceller, "_played_positions", lambda *args: np.zeros(10))


def test_one_match_doesnt_make_a_loudspeaker_of_headphones_found_since_the_devices_opened(monkeypatch, caplog):
    # At the PC on 28 November, with headphones on: one measurement in a few found a match between
    # Nova's voice and the user's talking over it, and each took the voice's cutting in away.
    canceller = _canceller(monkeypatch, FakeSpeex())
    _play_unheard(canceller, _music(16.0))
    assert canceller.unheard and canceller.ready
    _measuring(monkeypatch, canceller, [1650, None, 5000, None])
    # Only these measurements' lines are read: finding the headphones, above, said so once already.
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="voice_assistant.echo"):
        for _ in range(4):
            canceller.measure()
            assert canceller.unheard and canceller.ready and canceller.delay is None
    assert "doesn't hear" not in caplog.text


def test_stray_matches_are_dropped_by_three_measurements_with_none(monkeypatch):
    canceller = _canceller(monkeypatch, FakeSpeex())
    _play_unheard(canceller, _music(16.0))
    # The same gap three times - but never twice without three which found nothing between them.
    _measuring(monkeypatch, canceller, [1650, None, None, None, 1650, None, None, None, 1650])
    for _ in range(9):
        canceller.measure()
    assert canceller.unheard and canceller.delay is None and list(canceller._measured) == [1650]


def test_a_gap_agreed_makes_a_loudspeaker_of_headphones(monkeypatch):
    canceller = _canceller(monkeypatch, FakeSpeex())
    _play_unheard(canceller, _music(16.0))
    # Headphones swapped for a loudspeaker part way through: it's lined up as ever, and heard from then.
    _measuring(monkeypatch, canceller, [1650, None, 1660, 1640])
    for _ in range(3):
        canceller.measure()
    assert canceller.unheard and canceller.delay is None
    canceller.measure()
    assert not canceller.unheard and canceller.ready and canceller.delay is not None


def test_headphones_only_remembered_are_found_again_before_one_match_is_ignored(monkeypatch):
    canceller = _canceller(monkeypatch, FakeSpeex())
    _play_unheard(canceller, _music(16.0))
    canceller.reset()
    # Still headphones: found again, after which the user's voice over Nova's changes nothing.
    _measuring(monkeypatch, canceller, [None, None, None, 1650])
    for _ in range(4):
        canceller.measure()
    assert canceller.unheard and canceller.ready


def test_headphones_found_are_only_remembered_once_the_speaker_is_opened_again(monkeypatch, caplog):
    canceller = _canceller(monkeypatch, FakeSpeex())
    _play_unheard(canceller, _music(16.0))
    # Switched off part way through a conversation, and the sound gone to a loudspeaker: the first match says so.
    canceller.played.opened()
    _measuring(monkeypatch, canceller, [1650])
    with caplog.at_level(logging.INFO, logger="voice_assistant.echo"):
        canceller.measure()
    assert not canceller.unheard and not canceller.ready
    assert "hears what's played after all" in caplog.text


def test_a_microphone_giving_no_sound_isnt_taken_for_one_which_doesnt_hear_the_speaker(monkeypatch):
    # Muted by its own button while a reply plays aloud: it says nothing either way. Taken for headphones, the
    # voice would cut in on the loudspeaker's own sound once it was unmuted.
    canceller = _canceller(monkeypatch, FakeSpeex())
    played = _music(16.0)
    for start in range(0, len(played), 2000):
        canceller.played.played(played[start:start + 2000].astype(np.float32) / 32767, 100.0 + start / RATE)
        canceller.process(np.zeros(2000, dtype=np.int16), 100.0 + start / RATE)
        if start and start % (RATE // 2) == 0:
            canceller.played.fit_clock()
            canceller.heard.fit_clock()
            if start % (2 * RATE) == 0:
                canceller.measure()
    assert not canceller.unheard and not canceller.ready and not canceller._unmatched


def test_a_clock_fitted_from_before_the_stream_was_forgotten_isnt_kept(monkeypatch):
    samples = Samples()
    for block in range(60):
        samples.add(np.zeros(2000, dtype=np.int16), 10.0 + block * 0.125)
    fit = np.polyfit
    # The stream is reopened while the fit is being worked out, as the measuring thread can be.
    monkeypatch.setattr(echo_module.np, "polyfit", lambda *args: (samples.forget(), fit(*args))[1])
    samples.fit_clock()
    assert samples.clock is None


def test_a_forgotten_stream_reads_back_as_silence_and_carries_on_counting():
    samples = Samples()
    samples.add(np.arange(1, 101, dtype=np.int16), start_time=None)
    samples.forget()
    assert samples.total == 100 and not np.any(samples.read(0, 100))
    samples.add(np.arange(101, 111, dtype=np.int16), start_time=None)
    assert list(samples.read(95, 20)) == [0] * 5 + list(range(101, 111)) + [0] * 5


def test_a_reset_during_a_measurement_isnt_undone_by_it(monkeypatch):
    canceller = _canceller(monkeypatch, FakeSpeex())

    def found_while_reset(*args):
        # The measuring thread is part way through its measurement when the devices are reopened.
        canceller.reset()
        return 1650

    monkeypatch.setattr(echo_module, "measure_delay", found_while_reset)
    monkeypatch.setattr(canceller, "_played_positions", lambda *args: np.zeros(10))
    for _ in range(4):
        canceller.measure()
    # What it measured was of the audio from before, so isn't kept, and can't be agreed with.
    assert not canceller._measured and canceller.delay is None and not canceller.ready


def test_a_measurement_is_noted_and_adopted_without_a_reset_between(monkeypatch):
    canceller = _canceller(monkeypatch, FakeSpeex())
    held = []

    class Noted(deque):
        def append(self, value):
            held.append(canceller._lock.locked())
            super().append(value)

        def clear(self):
            held.append(canceller._lock.locked())
            super().clear()

    canceller._measured = Noted(maxlen=echo_module.MEASUREMENTS_KEPT)
    monkeypatch.setattr(echo_module, "measure_delay", lambda *args: 1650)
    monkeypatch.setattr(canceller, "_played_positions", lambda *args: np.zeros(10))
    for _ in range(3):
        canceller.measure()
    canceller.reset()
    # Under the lock reset takes, or a reset could clear it as the middle of it is worked out.
    assert held == [True, True, True, True]


def test_stale_history_doesnt_give_the_old_gap_back_after_a_reset(monkeypatch):
    canceller = _canceller(monkeypatch, FakeSpeex())
    _play_and_hear(canceller, _music(16.0), delay=2000)
    assert canceller.ready
    canceller.reset()
    # Nothing new is heard or played, so the only thing to measure is what's left of before.
    for _ in range(5):
        canceller.played.fit_clock()
        canceller.heard.fit_clock()
        canceller.measure()
    assert canceller.delay is None and not canceller.ready


def test_after_a_reset_the_next_frame_heard_is_the_first_taken_out(monkeypatch):
    canceller = _canceller(monkeypatch, FakeSpeex())
    canceller.process(np.zeros(100, dtype=np.int16), 100.0)
    assert len(canceller._pending) == 100
    canceller.reset()
    # Nothing of the old stream is held back to be joined to the new.
    assert len(canceller._pending) == 0 and canceller._done == canceller.heard.total
    out = canceller.process(np.ones(256, dtype=np.int16), 200.0)
    assert len(out) == 256


def test_an_unengaged_canceller_leaves_the_microphone_as_it_is_and_keeps_nothing(monkeypatch):
    canceller = _canceller(monkeypatch, FakeSpeex(), engaged=False)
    played = _music(2.0)
    canceller.played.played(played.astype(np.float32) / 32767, 100.0)
    heard = _echo_of(played, delay=2000)
    out = canceller.process(heard, 100.0)
    # The very same audio, not a copy with a little taken off the end.
    assert out is heard
    assert canceller.played.total == 0 and canceller.heard.total == 0
    # Not ready, though a gap was found before it was let go of.
    canceller.delay = 1000
    assert not canceller.ready


def test_engaging_the_canceller_resets_it_and_starts_keeping_what_is_played(monkeypatch):
    canceller = _canceller(monkeypatch, FakeSpeex(), engaged=False)
    resets = canceller.speex.resets
    canceller.engaged = True
    assert canceller.engaged and canceller.speex.resets == resets + 1
    canceller.played.played(np.zeros(480, dtype=np.float32) + 0.5, 100.0)
    assert canceller.played.total > 0
    out = canceller.process(np.ones(512, dtype=np.int16), 100.0)
    assert len(out) == 512
    # Setting what it already is does nothing, as devices not opened afresh aren't lined up afresh.
    canceller.engaged = True
    assert canceller.speex.resets == resets + 1
    canceller.engaged = False
    assert not canceller.engaged and not canceller.ready
    total = canceller.played.total
    canceller.played.played(np.zeros(480, dtype=np.float32) + 0.5, 100.1)
    assert canceller.played.total == total


def test_a_canceller_made_for_a_computer_starts_unengaged(monkeypatch, make_config):
    monkeypatch.setattr(echo_module.threading, "Thread", lambda **kwargs: type("T", (), {"start": lambda self: None})())
    monkeypatch.setattr(echo_module, "Speex", FakeSpeex)
    config = make_config(audio={"echo_cancellation": True})
    assert make_echo_canceller(config, 48000).engaged
    assert not make_echo_canceller(config, 48000, engaged=False).engaged


# On Windows, where the library is shipped with the install

@pytest.mark.parametrize("name", ["speexdsp.dll", "libspeexdsp-1.dll"])
def test_on_windows_the_shipped_library_is_loaded(tmp_path, monkeypatch, name):
    monkeypatch.setattr(echo_module, "_on_windows", lambda: True)
    monkeypatch.setattr(echo_module.paths, "DATA_DIR", str(tmp_path))
    assert library_path() is None
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / name).write_bytes(b"")
    assert library_path() == str(tmp_path / "lib" / name)


def test_on_windows_without_the_library_there_is_no_canceller(make_config, tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(echo_module, "_on_windows", lambda: True)
    monkeypatch.setattr(echo_module.paths, "DATA_DIR", str(tmp_path))
    with caplog.at_level(logging.WARNING, logger=echo_module.__name__):
        assert make_echo_canceller(make_config(audio={"echo_cancellation": True}), 48000) is None
    assert "No echo cancelling" in caplog.text


# With speexdsp itself

@needs_speex
def test_speexdsp_takes_most_of_an_echo_out():
    speex = Speex()
    played = _music(6.0)
    heard = _echo_of(played, delay=0)
    out = np.concatenate([speex.cancel(heard[i:i + 256], played[i:i + 256])
                          for i in range(0, len(played) - 255, 256)])
    # Once it has learnt the room - the last two seconds - the echo is far quieter.
    last = slice(-2 * RATE, None)
    before = np.sqrt(np.mean(heard[last].astype(np.float64) ** 2))
    after = np.sqrt(np.mean(out[last].astype(np.float64) ** 2))
    assert 20 * np.log10(before / after) > 15


@needs_speex
def test_the_whole_canceller_finds_the_gap_and_cancels(monkeypatch):
    canceller = _canceller(monkeypatch, Speex())
    played = _music(24.0)
    heard, out = _play_and_hear(canceller, played, delay=2320, heard_rate=RATE * 1.002876)
    last = slice(-2 * RATE, None)
    before = np.sqrt(np.mean(heard[last].astype(np.float64) ** 2))
    after = np.sqrt(np.mean(out[-len(heard[last]):].astype(np.float64) ** 2))
    assert canceller.delay is not None and 20 * np.log10(before / after) > 15


def test_the_mac_finds_speexdsp_in_its_data_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(echo_module.sys, "platform", "darwin")
    monkeypatch.setattr(echo_module.os, "name", "posix")
    monkeypatch.setattr(echo_module.paths, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(echo_module.ctypes.util, "find_library", lambda name: "/system/libspeexdsp.dylib")
    assert library_path() == "/system/libspeexdsp.dylib"
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / echo_module.MAC_LIBRARY).write_bytes(b"")
    assert library_path() == str(tmp_path / "lib" / "libspeexdsp.1.dylib")
