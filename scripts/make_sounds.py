"""
Make Sounds.

Makes candidates for five of Nova's sounds - what an alarm rings with, the sound before an
announcement, the chime which stands in for "Okay.", the timer's beep and the volume beep -
from sums alone: sine waves, their overtones, and the envelopes which shape them. No
recording and no other file goes into them, so Nova can say exactly how each was made.

Run with a folder, one outside Nova's own, it writes two or three candidates of each sound
there to choose between by ear, named so a letter picks one (timer_beep.a.wav), and
candidates.txt beside them, which says what each is and what to listen for:

    python scripts/make_sounds.py ~/nova-sound-candidates

Run with Nova's sounds folder and a letter for each sound chosen, it writes those under
their real names, and nothing else. A sound left out is left as it is:

    python scripts/make_sounds.py sounds alarm_sound=a announcement_sound=a success_chime=a timer_beep=a volume_beep=a

It needs numpy and nothing else, and it plays nothing: the files are opened by hand. There
is no clock and no chance in it, so a sound can be made again whenever it is wanted. (The
same machine gives the same bytes every time; numpy's sums round differently on an ARM
processor and an Intel one, which can move a sample by one level out of 65,536.)

Each candidate is as long as the sound it replaces and as loud, so the volumes already set
mean what they did - see SOUNDS and loudness().
"""

import functools
import math
import os
import struct
import sys
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np

PROJECT_DIRECTORY = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Where the sounds in use are kept. Candidates are never written there: git ignores a .wav
# anywhere else, but not in it.
SOUNDS_FOLDER = os.path.join(PROJECT_DIRECTORY, "sounds")

# The file written beside the candidates, which says what each is.
NOTES = "candidates.txt"

# Every sound of Nova's is 48,000 samples a second, one channel, 16 bits.
RATE = 48000

# No sample is louder than this share of full scale (1 dB under it), which leaves room
# for a speaker at another rate to resample the sound without clipping it.
PEAK_CEILING = 10 ** (-1 / 20)

# What a file says made it, in its own header - as the sounds these replace said only
# that ffmpeg had converted them from something else.
MADE_BY = "Nova, scripts/make_sounds.py"


def _pitch(semitones: int) -> float:
    """The frequency so many semitones above the A at 440 Hz, in equal temperament."""
    return 440.0 * 2 ** (semitones / 12)


# The notes used. The five sounds made for Nova before these are each a rising or falling
# fifth of plain tones: A4 and E5 (ready), C5 and G5 (the microphone on and off), E5 and
# B5 (listening, and not heard). These keep to those notes and their octaves.
A4, C5, E5, G5, A5, B5 = (_pitch(semitones) for semitones in (0, 3, 7, 10, 12, 14))
C6, E6, G6 = (_pitch(semitones) for semitones in (15, 19, 22))

# What a note is made of: each overtone as a multiple of the note's frequency, and its
# height as a share of the note's own.
#
# A plain tone with a faint octave over it, which is what Nova's own five sounds are
# (their octave measures 16 to 24 dB under the note).
_PLAIN = ((1, 1.0), (2, 0.12))
# A struck bar, as on a marimba or a vibraphone, whose makers tune its first overtone to
# two octaves over the note. In a ringing note the overtones die sooner than the note
# (see _note), which leaves the knock of the mallet at its start and a plain tone after.
_BAR = ((1, 1.0), (4, 0.25), (10, 0.05))
# A tone with a sixth of its third overtone, which flattens the top of the wave, so it
# carries more sound under the same peak: for the beeps which must be loud.
_FLAT = ((1, 1.0), (3, 1 / 6))
# The first three overtones of a square wave: the hollow buzz of a digital clock.
_REED = ((1, 1.0), (3, 1 / 3), (5, 1 / 5))


def _track(seconds: float) -> np.ndarray:
    """Silence of a length, to lay notes on."""
    return np.zeros(int(round(seconds * RATE)))


def _lay(track: np.ndarray, at: float, sound: np.ndarray, share: float = 1.0) -> None:
    """Adds a sound to a track, starting so many seconds in."""
    start = int(round(at * RATE))
    track[start:start + len(sound)] += share * sound


def _shape(count: int, attack: float, release: float) -> np.ndarray:
    """
    A sound's rise and fall: up from nothing over the attack and back down to nothing over
    the release, each half a cosine wave, so it neither starts nor stops with a click.

    Args:
        count: How many samples the sound has.
        attack: Seconds it rises over.
        release: Seconds it falls over, at its end.
    """
    shape = np.ones(count)
    rise = int(round(attack * RATE))
    fall = int(round(release * RATE))
    shape[:rise] *= 0.5 - 0.5 * np.cos(np.pi * np.arange(rise) / rise)
    shape[count - fall:] *= 0.5 + 0.5 * np.cos(np.pi * (np.arange(fall) + 1) / fall)
    return shape


def _note(frequency: float, seconds: float, overtones: Sequence[Tuple[float, float]] = _PLAIN,
          attack: float = 0.004, ring: Optional[float] = None, release: float = 0.02) -> np.ndarray:
    """
    One note.

    Args:
        frequency: Its pitch, in Hz.
        seconds: How long it lasts, from nothing to nothing.
        overtones: What it is made of - see _PLAIN.
        attack: Seconds it rises over.
        ring: For a struck note, the seconds in which it dies to about a third (1/e) of
            its height. An overtone at so many times the note's frequency dies that many
            times sooner, as the overtones of a struck bar or bell do. None holds the
            note steady instead.
        release: Seconds it falls to nothing over, at its end.

    Returns:
        The samples, the note itself at a height of 1 before it dies away.
    """
    time = np.arange(int(round(seconds * RATE))) / RATE
    note = np.zeros(len(time))
    for multiple, share in overtones:
        wave = share * np.sin(2 * np.pi * frequency * multiple * time)
        if ring is not None:
            wave *= np.exp(-time * multiple / ring)
        note += wave
    return note * _shape(len(time), attack, release)


def _swept(frequencies: np.ndarray, attack: float, ring: Optional[float], release: float) -> np.ndarray:
    """
    A plain tone whose pitch moves, without a break in its wave.

    Args:
        frequencies: Its pitch at each sample, in Hz.
        attack: Seconds it rises over.
        ring: The seconds in which it dies to about a third, or None to hold it steady.
        release: Seconds it falls to nothing over, at its end.
    """
    time = np.arange(len(frequencies)) / RATE
    tone = np.sin(2 * np.pi * np.cumsum(frequencies) / RATE)
    if ring is not None:
        tone *= np.exp(-time / ring)
    return tone * _shape(len(time), attack, release)


# The chime which stands in for "Okay.", many times a day: short, soft, and nothing to
# tire of. It mustn't be taken for the two rising notes of the microphone coming on (C5
# to G5) or of Nova listening (E5 to B5).

def _success_bell() -> np.ndarray:
    track = _track(0.53)
    _lay(track, 0.01, _note(A5, 0.5, _PLAIN, ring=0.085, release=0.06))
    return track


def _success_step() -> np.ndarray:
    track = _track(0.53)
    _lay(track, 0.01, _note(C6, 0.075, _PLAIN, ring=0.085))
    _lay(track, 0.085, _note(E6, 0.42, _PLAIN, ring=0.075, release=0.06))
    return track


def _success_drop() -> np.ndarray:
    track = _track(0.53)
    # The pitch climbs a fifth, from A5 to E6, in its first 45 thousandths of a second.
    time = np.arange(int(round(0.16 * RATE))) / RATE
    frequencies = A5 * (E6 / A5) ** np.minimum(time / 0.045, 1.0)
    _lay(track, 0.01, _swept(frequencies, attack=0.003, ring=0.03, release=0.03))
    return track


# The volume beep, played at the volume just set, as its measure. Dragging a slider stops
# one beep with the next (see Session.boop), so each starts at once and is loudest first.
# All are between 780 and 1,320 Hz, where small speakers and quiet settings both carry.

def _volume_beep() -> np.ndarray:
    track = _track(0.82)
    _lay(track, 0.01, _note(A5, 0.18, _PLAIN, attack=0.008, release=0.015))
    return track


def _volume_pips() -> np.ndarray:
    track = _track(0.82)
    for at in (0.01, 0.13):
        _lay(track, at, _note(E6, 0.07, _PLAIN, attack=0.005, release=0.012))
    return track


def _volume_bar() -> np.ndarray:
    track = _track(0.82)
    _lay(track, 0.01, _note(G5, 0.75, _BAR, ring=0.16, release=0.1))
    return track


# The timer's beep, for a timer with no name: something to act on at once, so it is the
# loudest of Nova's sounds by far, and high (1,050 to 1,570 Hz), where it carries to the
# next room. Nova says which timer it is straight after it, then plays it again.

def _timer_pips() -> np.ndarray:
    track = _track(3.48)
    for group in range(4):
        for pip in range(4):
            _lay(track, 0.02 + 0.87 * group + 0.15 * pip, _note(E6, 0.09, _FLAT, release=0.008))
    return track


def _timer_call() -> np.ndarray:
    track = _track(3.48)
    for run in range(3):
        start = 0.02 + 1.3 * run
        _lay(track, start, _note(C6, 0.14, _FLAT, attack=0.006, release=0.012))
        _lay(track, start + 0.15, _note(E6, 0.14, _FLAT, attack=0.006, release=0.012))
        _lay(track, start + 0.30, _note(G6, 0.30, _FLAT, attack=0.006, release=0.03))
    return track


def _timer_warble() -> np.ndarray:
    track = _track(3.48)
    # The pitch goes from E6 to G6 and back eleven times a second, sliding from one to the
    # other rather than jumping, as an electronic bell's does.
    time = np.arange(int(round(0.9 * RATE))) / RATE
    swing = np.clip(4 * np.sin(2 * np.pi * 11 * time), -1, 1)
    frequencies = E6 + (G6 - E6) * (0.5 + 0.5 * swing)
    ring = _swept(frequencies, attack=0.008, ring=None, release=0.03)
    for at in (0.02, 1.2, 2.38):
        _lay(track, at, ring)
    return track


# The sound before an announcement - a reminder, an alert, a message: it says words are
# coming, and is in no hurry, unlike the timer's. Its four seconds are a sound which rings
# or fades out into the words, not one which stops short of them.

def _announcement_climb() -> np.ndarray:
    track = _track(4.0)
    for step, pitch in enumerate((C5, E5, G5, C6)):
        at = 0.02 + 0.4 * step
        _lay(track, at, _note(pitch, 3.9 - at, _BAR, ring=0.5, release=0.4))
    return track


def _announcement_swell() -> np.ndarray:
    track = _track(4.0)
    for step, pitch in enumerate((A4, E5, B5)):
        at = 0.02 + 0.3 * step
        _lay(track, at, _note(pitch, 3.8 - at, _PLAIN, attack=0.6, release=1.6))
    return track


def _announcement_echo() -> np.ndarray:
    track = _track(4.0)
    for echo in range(6):
        at = 0.02 + 0.5 * echo
        _lay(track, at, _note(G5, min(1.6, 3.9 - at), _BAR, ring=0.3, release=0.3), share=0.5 ** echo)
    return track


# What an alarm rings with. Nova plays it in bursts of three seconds with a second between
# them to say "stop" into, each burst cut from the sound where the last stopped, and from
# its beginning again past its end (see Ringing._ring_alarm). Nova makes the bursts louder
# itself as a cycle goes on, from under a third to full. So the sound has no beginning or
# end of its own: it is the same strength all through, exactly 34 seconds, so that it
# runs on from its end into its beginning in step, and silent at every half second, where
# a burst is cut, so no cut clicks. A sleeper is woken more surely by middling pitches with
# overtones than by one thin high tone (the finding which bedroom smoke alarms' 520 Hz
# signal rests on), so all three have their notes between 440 and 1,320 Hz.

def _alarm_tune() -> np.ndarray:
    track = _track(34.0)
    # Two seconds up and down the chord of C, then two up and down the chord of A minor.
    bars = ((C5, E5, G5, C6, E6, C6, G5, E5), (A4, C5, E5, A5, C6, A5, E5, C5))
    for quarter in range(int(34.0 / 0.25)):
        pitch = bars[quarter // 8 % 2][quarter % 8]
        _lay(track, 0.25 * quarter + 0.005, _note(pitch, 0.235, _BAR, attack=0.003, ring=0.07, release=0.03))
    return track


def _alarm_chime() -> np.ndarray:
    track = _track(34.0)
    # The three rising fifths of Nova's own sounds, a second each, so a burst is all three.
    pairs = ((A4, E5), (C5, G5), (E5, B5))
    for half in range(int(34.0 / 0.5)):
        pitch = pairs[half // 2 % 3][half % 2]
        _lay(track, 0.5 * half + 0.005, _note(pitch, 0.485, _PLAIN, ring=0.16, release=0.08))
    return track


def _alarm_beeps() -> np.ndarray:
    track = _track(34.0)
    for second in range(34):
        for pip in range(4):
            _lay(track, second + 0.005 + 0.11 * pip, _note(C6, 0.065, _REED, attack=0.003, release=0.006))
    return track


class Candidate(NamedTuple):
    """One way a sound could be made, to choose between by ear."""
    letter: str
    make: Callable[[], np.ndarray]
    # What a listener hears, and why it suits the sound's job - for candidates.txt.
    what: str
    why: str


class Sound(NamedTuple):
    """One of Nova's sounds, and what its candidates keep to."""
    # What it is for, and what to listen for in choosing one - for candidates.txt.
    job: str
    listen: str
    # Its length in seconds.
    seconds: float
    # How loud it is, and the length of the stretch that is taken over - see loudness().
    loud: float
    over: float
    candidates: Tuple[Candidate, ...]


# The lengths and loudnesses are those of the files these replace (sounds/ as it was on
# 17 December 2026, measured with loudness() below), so each plays for as long and as loud
# as before at the volumes already set. A short sound's loudness is taken over its loudest
# eighth of a second, which is about how long the ear takes to judge one; the alarm's over
# three seconds, a burst of it. The alarm in use faded in and out: its loudest burst
# measured -19.4 dB and its middle ones about -20.7, and its candidates are between the
# two all through.
SOUNDS: Dict[str, Sound] = {
    "alarm_sound": Sound(
        "What an alarm rings with, in bursts of three seconds which grow from quiet to full.",
        "Skip to the middle and listen to three seconds from there, as Nova plays it from wherever it "
        "had got to. Try it quiet, as it begins. Would it wake you, and could you bear two minutes of it?",
        34.0, -20.0, 3.0, (
            Candidate("a", _alarm_tune,
                      "A marimba tune: four quick wooden notes a second, running up a chord and back "
                      "down, then the same on the chord beside it.",
                      "The lively one, and a tune rather than a signal: brisk and bright enough to "
                      "wake to, without the bite of beeps."),
            Candidate("b", _alarm_chime,
                      "A slow chime: two soft bell notes a second, the second higher, climbing over "
                      "three seconds through the notes of Nova's ready, microphone and listening sounds.",
                      "The calm one, and the nearest to Nova's other sounds. Each burst is one whole "
                      "climb."),
            Candidate("c", _alarm_beeps,
                      "A digital alarm clock: four sharp beeps, a pause, four sharp beeps.",
                      "The stern one. Nobody takes it for anything but an alarm, and it is the "
                      "hardest of the three to sleep through."),
        )),
    "announcement_sound": Sound(
        "Played before Nova says a reminder, an alert or a message.",
        "Words follow it at once. Is it plain that something is about to be said, and are four seconds "
        "of it welcome several times a day?",
        4.0, -13.1, 0.125, (
            Candidate("a", _announcement_climb,
                      "Four bell notes climbing a chord, each ringing on under the next.",
                      "The sound a station plays before an announcement: it says words are coming."),
            Candidate("b", _announcement_swell,
                      "A chord which swells up out of nothing and fades, with no strike at all.",
                      "The gentlest, for a sound heard many times a day. Its notes are the three "
                      "which Nova's ready and listening sounds are made of. With no sharp start, it "
                      "is the easiest to miss from across a room."),
            Candidate("c", _announcement_echo,
                      "One bell note and its echoes, each softer than the last.",
                      "One note, so it can't be taken for the timer's beep or the alarm, and the "
                      "echoes dying away lead into the words."),
        )),
    "success_chime": Sound(
        'Stands in for "Okay." when something was done.',
        "It is heard many times a day. Play it ten times over: does it still sit well?",
        0.53, -17.5, 0.125, (
            Candidate("a", _success_bell,
                      "One soft bell note which dies away in half a second.",
                      "One note is the least there is to tire of, many times a day."),
            Candidate("b", _success_step,
                      "Two quick high notes, the second a step up: a small ta-da.",
                      "It sounds finished. It is higher and closer together than the two notes of "
                      "the microphone coming on, so the two aren't mixed up."),
            Candidate("c", _success_drop,
                      "A drop of water: one short blip which slides upwards, with no ring.",
                      "The shortest and driest, over in a tenth of a second."),
        )),
    "timer_beep": Sound(
        "What a timer with no name rings with, before Nova says which timer it is.",
        "It rings, Nova says which timer, and it rings again, until it is answered. Would you hear it "
        "from the next room, and tell it from the alarm?",
        3.48, -4.5, 0.125, (
            Candidate("a", _timer_pips,
                      "A kitchen timer: four quick high pips, four times.",
                      "The plainest way to say a timer has ended."),
            Candidate("b", _timer_call,
                      "Three notes running up a chord, three times, like a microwave's tune when it "
                      "has finished.",
                      "A call to come and do something, with a tune to tell it from an alarm."),
            Candidate("c", _timer_warble,
                      "An electronic bell: a fast warble between two notes, three rings of it.",
                      "A warble is the hardest of the three to ignore from another room."),
        )),
    "volume_beep": Sound(
        "Played at the volume just set, to show how loud that is.",
        "Turn the volume well down and play it. Can you still hear it, and judge the volume by it?",
        0.82, -10.3, 0.125, (
            Candidate("a", _volume_beep,
                      "One plain, steady beep, a sixth of a second long.",
                      "A steady note is the easiest to judge a volume by, and it comes at once, so "
                      "dragging a slider loses none of it."),
            Candidate("b", _volume_pips,
                      "Two short high pips.",
                      "Higher and sharper, so it is easier to catch with the volume very low."),
            Candidate("c", _volume_bar,
                      "One soft wooden note which rings for half a second.",
                      "The gentlest. The volume is judged by its start, which is its loudest part."),
        )),
}


def _a_weighting(frequencies: np.ndarray) -> np.ndarray:
    """
    How much the ear makes of each frequency beside one at 1,000 Hz: the A-weighting curve
    of sound level meters, which turns down the low notes (and the very high) that are
    heard as quieter than they measure.
    """
    squares = frequencies.astype(np.float64) ** 2
    weights = (12194.0 ** 2 * squares ** 2) / (
        (squares + 20.6 ** 2) * np.sqrt((squares + 107.7 ** 2) * (squares + 737.9 ** 2)) * (squares + 12194.0 ** 2))
    return weights * 10 ** (2.0 / 20)


def loudness(samples: np.ndarray, over: float) -> float:
    """
    How loud a sound is: the A-weighted level of its loudest stretch of a length.

    Args:
        samples: The sound, as floats where full scale is 1.
        over: The length of the stretch, in seconds. Twenty-five stretches are tried
            across each such length.

    Returns:
        The level in dB, where a full-scale sine wave at 1,000 Hz is -3.
    """
    spectrum = np.fft.rfft(samples) * _a_weighting(np.fft.rfftfreq(len(samples), 1 / RATE))
    power = np.concatenate([[0.0], np.cumsum(np.fft.irfft(spectrum, len(samples)) ** 2)])
    stretch = min(len(samples), int(round(over * RATE)))
    starts = np.arange(0, len(samples) - stretch + 1, max(1, stretch // 25))
    return 10 * math.log10(max(((power[starts + stretch] - power[starts]) / stretch).max(), 1e-12))


@functools.lru_cache(maxsize=None)
def candidate(name: str, letter: str) -> np.ndarray:
    """
    A candidate, finished: as long as its sound should be, and as loud.

    Args:
        name: Which sound, one of SOUNDS.
        letter: Which candidate of it.

    Returns:
        Its samples as 16-bit integers, not to be written to.

    Raises:
        ValueError: If there is no such sound or candidate, or the candidate can't be made
            as loud as its sound should be without passing PEAK_CEILING.
    """
    if name not in SOUNDS:
        raise ValueError(f"There is no sound called {name}. The sounds are {', '.join(SOUNDS)}.")
    sound = SOUNDS[name]
    made = [one for one in sound.candidates if one.letter == letter]
    if not made:
        letters = ", ".join(one.letter for one in sound.candidates)
        raise ValueError(f"There is no {name} {letter}. Its candidates are {letters}.")
    samples = made[0].make()
    if len(samples) != int(round(sound.seconds * RATE)):
        raise ValueError(f"{name} {letter} is {len(samples) / RATE} seconds long, not {sound.seconds}.")
    samples = samples * 10 ** ((sound.loud - loudness(samples, sound.over)) / 20)
    if np.abs(samples).max() > PEAK_CEILING:
        raise ValueError(f"{name} {letter} can't be as loud as {sound.loud} dB without clipping.")
    finished = np.round(samples * 32767).astype("<i2")
    finished.setflags(write=False)
    return finished


def _chunk(kind: bytes, data: bytes) -> bytes:
    """One chunk of a WAV file: its kind, length and data, padded to an even length."""
    return kind + struct.pack("<I", len(data)) + data + b"\x00" * (len(data) % 2)


def wav(samples: np.ndarray, title: str) -> bytes:
    """
    A WAV file, written with struct only.

    Args:
        samples: The sound, as 16-bit integers.
        title: What the file says it is, like "success_chime.a".

    Returns:
        The file's bytes: 48,000 Hz, one channel, 16 bits, with the title and MADE_BY in its
        header (a LIST chunk, where ffmpeg left its name in the files these replace).
    """
    form = struct.pack("<HHIIHH", 1, 1, RATE, RATE * 2, 2, 16)
    told = b"INFO" + b"".join(_chunk(kind, text.encode("ascii") + b"\x00")
                              for kind, text in ((b"INAM", title), (b"ISFT", MADE_BY)))
    body = b"WAVE" + _chunk(b"fmt ", form) + _chunk(b"LIST", told) + _chunk(b"data", samples.astype("<i2").tobytes())
    return b"RIFF" + struct.pack("<I", len(body)) + body


def notes() -> str:
    """What candidates.txt says: what each sound is for, what to listen for, and each candidate in plain words."""
    lines = ["Candidates for five of Nova's sounds, made by scripts/make_sounds.py from sums alone: sine",
             "waves, their overtones and envelopes. Open a file to hear it. None is in use until it is",
             "chosen, which is done from Nova's own folder, with a letter for each sound:",
             "",
             "    python scripts/make_sounds.py sounds " + " ".join(f"{name}=a" for name in SOUNDS),
             "",
             "Each is as long as the sound it would replace and measures as loud, so the volumes already",
             "set should still suit it. Only an ear can say whether they do."]
    for name, sound in SOUNDS.items():
        lines += ["", "", f"{name}: {sound.job}", f"{sound.listen}"]
        for one in sound.candidates:
            lines += ["", f"  {name}.{one.letter}.wav", f"      {one.what}", f"      {one.why}"]
    return "\n".join(lines) + "\n"


def _write(path: str, data: bytes) -> None:
    with open(path, "wb") as handle:
        handle.write(data)


def main(folder: str, choices: Optional[Dict[str, str]] = None) -> List[str]:
    """
    Writes every candidate and candidates.txt into the folder - or, given choices, only the
    candidates chosen, under their sounds' real names.

    Args:
        folder: Where they go; it is made if it isn't there.
        choices: The letter chosen for each sound to put in place, by the sound's name. A
            sound left out is left alone.

    Returns:
        The names of the files written.

    Raises:
        ValueError: If a choice names a sound or a letter there isn't, or the candidates
            are asked for in Nova's own sounds folder - before anything is written.
    """
    if choices:
        files = {f"{name}.wav": wav(candidate(name, letter), f"{name}.{letter}") for name, letter in choices.items()}
    elif os.path.realpath(folder) == os.path.realpath(SOUNDS_FOLDER):
        raise ValueError("The candidates don't go in Nova's own sounds folder. Name another folder for them.")
    else:
        files = {f"{name}.{one.letter}.wav": wav(candidate(name, one.letter), f"{name}.{one.letter}")
                 for name, sound in SOUNDS.items() for one in sound.candidates}
        files[NOTES] = notes().encode("utf-8")
    os.makedirs(folder, exist_ok=True)
    for name, data in files.items():
        _write(os.path.join(folder, name), data)
    return list(files)


USAGE = """usage: python scripts/make_sounds.py <folder>
           writes every candidate into the folder, with candidates.txt to say what each is
       python scripts/make_sounds.py sounds <sound>=<letter> ...
           writes the candidates chosen into Nova's sounds folder, under their real names"""


if __name__ == "__main__":
    arguments = sys.argv[1:]
    if not arguments or arguments[0].startswith("-") or "=" in arguments[0]:
        sys.exit(USAGE)
    if not all(argument.count("=") == 1 for argument in arguments[1:]):
        sys.exit(USAGE)
    chosen = dict(argument.split("=") for argument in arguments[1:])
    try:
        main(arguments[0], chosen)
    except ValueError as error:
        sys.exit(str(error))
    if chosen:
        for sound_name, chosen_letter in chosen.items():
            print(f"{os.path.join(arguments[0], sound_name)}.wav is candidate {chosen_letter}.")
    else:
        print(f"The candidates are in {arguments[0]}, and {NOTES} there says what each is.")
