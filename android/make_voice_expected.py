"""
Works out what is left of a made-up voice in a made-up car once the voice which was played is taken out of
it, for VoiceRemoverTest.kt to hold the phone's own sums to. It needs numpy and scipy. From the top of the
repository:

    venv/bin/python -I android/make_voice_expected.py > android/app/src/test/resources/voice_expected.json

This is the method as it was tried out on real drives, written the short way. The phone's differs in two things
which make no difference here, as this car's lag only drifts: it notices when the lag changes, and it leaves
alone what a filter would only make louder.
"""

import json
import zlib

import numpy as np
from scipy.linalg import solve_toeplitz
from scipy.signal import fftconvolve

RATE = 16000
SECONDS = 15

STEP = 8000
PAST = 96000
TAPS = 2400
BEFORE = 400
LONGEST_LAG = 24000

# Every so many samples of what is left are written down. It is no divisor of a step, nor of any rate here.
SHARE = 29


def noise(seed: int, count: int) -> np.ndarray:
    """
    Args:
        seed: Where to begin.
        count: How many samples to make.

    Returns:
        Noise from -1000 to 1000.
    """
    samples = []
    for _ in range(count):
        seed = (1103515245 * seed + 12345) % 2 ** 31
        samples.append((seed >> 16) % 2001 - 1000)
    return np.array(samples, dtype=np.float64)


def voice(seconds: np.ndarray, hiss: np.ndarray) -> np.ndarray:
    """
    Args:
        seconds: The moments to give it at, none of which has to be a sample's.
        hiss: The noise in it, at 16 kHz.

    Returns:
        Something like a voice: a gliding pitch with what is above it, and breath, in syllables. It is
        silent up to 0.
    """
    turns = 120 * seconds - 20 * np.cos(2 * np.pi * 0.4 * seconds) / (2 * np.pi * 0.4)
    tones = np.zeros(len(seconds))
    for k in range(1, 31):
        tones += np.sin(2 * np.pi * k * turns) / k
    place = np.maximum(seconds * RATE, 0)
    whole = np.floor(place).astype(int)
    part = place - whole
    breath = hiss[whole] * (1 - part) + hiss[whole + 1] * part
    loudness = np.where(seconds > 0, np.maximum(0, np.sin(2 * np.pi * 2.3 * seconds) + 0.4), 0)
    return loudness * (2500 * tones + breath)


def car(seconds: np.ndarray, hiss: np.ndarray) -> np.ndarray:
    """
    Args:
        seconds: The moments to give it at.
        hiss: The noise in the voice.

    Returns:
        The voice as it comes to the microphone: 180 ms late and by three ways, with a clock which is
        50 parts in a million slower.
    """
    slower = seconds * (1 - 50e-6)
    return 0.6 * voice(slower - 0.18, hiss) - 0.3 * voice(slower - 0.187, hiss) + 0.2 * voice(slower - 0.205, hiss)


def road(count: int) -> np.ndarray:
    """
    Args:
        count: How many samples to make.

    Returns:
        A car's own noise, most of it low.
    """
    samples, last = [], 0.0
    for sample in noise(7, count):
        last = 0.9 * last + sample
        samples.append(0.1 * last)
    return np.array(samples)


def find_lag(heard: np.ndarray, played: np.ndarray, first: int, longest: int) -> int:
    """
    Args:
        heard: What the microphone heard up to now.
        played: What was played up to now.
        first: The first sample of what was heard to look at.
        longest: The longest lag to look for, in samples.

    Returns:
        How many samples later than it was played the voice is heard.
    """
    before = np.concatenate([np.zeros(longest), played])[first:]
    return longest - int(np.argmax(np.abs(fftconvolve(before, heard[first:][::-1], mode="valid"))))


def remove(heard: np.ndarray, played: np.ndarray) -> tuple[np.ndarray, list[int], list[int]]:
    """
    Args:
        heard: What the microphone heard.
        played: What was played meanwhile.

    Returns:
        What is left, and the lags which were found: in the last six seconds, which are used, and in
        everything until then, which a phone can't keep.
    """
    left, lags, lags_of_all, lag = heard.copy(), [], [], 0
    for now in range(2 * STEP, len(heard), STEP):
        if now % (2 * STEP) == 0:
            lag = find_lag(heard[:now], played[:now], max(0, now - PAST), LONGEST_LAG)
            lags.append(lag)
            lags_of_all.append(find_lag(heard[:now], played[:now], 0, LONGEST_LAG))
        delay = max(0, lag - BEFORE)
        first = max(delay, now - PAST)
        if now - first < 12000:
            continue
        late = np.concatenate([np.zeros(delay), played])
        x, y = late[first:now], heard[first:now]
        if np.mean(x[-STEP:] ** 2) < 100:
            continue
        size = 2 ** 18
        x_turned, y_turned = np.fft.rfft(x, size), np.fft.rfft(y, size)
        itself = np.fft.irfft(x_turned * x_turned.conj(), size)[:TAPS]
        together = np.fft.irfft(y_turned * x_turned.conj(), size)[:TAPS]
        itself[0] *= 1.001
        taps = solve_toeplitz(itself, together)
        before, end = max(0, now - TAPS), min(now + STEP, len(heard))
        left[now:end] -= fftconvolve(late[before:end], taps)[now - before:end - before]
    return left, lags, lags_of_all


def main():
    """Prints it all."""
    count = SECONDS * RATE
    seconds = np.arange(count) / RATE
    hiss = noise(1, count + 2)
    # Rounded in the same way in both languages, whose own ways differ at a half.
    played = np.floor(voice(seconds, hiss) + 0.5)
    heard = np.floor(car(seconds, hiss) + road(count) + 0.5)
    left, lags, lags_of_all = remove(heard, played)
    print(json.dumps({
        # For the test to see first that it made the same sounds.
        "played": zlib.crc32(played.astype("<i2").tobytes()), "heard": zlib.crc32(heard.astype("<i2").tobytes()),
        "lags": lags, "lags_of_all": lags_of_all, "share": SHARE, "left": [round(float(x)) for x in left[::SHARE]]}))


if __name__ == "__main__":
    main()
