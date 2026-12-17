"""
Make Sounds Test
Checks the candidates the script makes for Nova's sounds: that each is in the form the
speaker plays, as long and as loud as the sound in use which it would replace, never
clipped, silent at both ends and without a steady offset, and the same every time it is
made - that the alarm is as loud at any point as at any other, and silent wherever Nova
cuts it into bursts - and that the script makes them from its own sums, reading no file.

Nothing here plays a sound: every check is on the numbers.
"""

import ast
import functools
import importlib.util
import io
import os
import struct
import wave
import zlib

import pytest

np = pytest.importorskip("numpy")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "make_sounds.py")
SOUNDS = os.path.join(ROOT, "sounds")

# The form of every sound of Nova's: samples a second, channels, bytes a sample.
FORM = (48000, 1, 2)
RATE = FORM[0]


def load_make_sounds():
    """Imports scripts/make_sounds.py, which isn't in a package."""
    spec = importlib.util.spec_from_file_location("make_sounds", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


make_sounds = load_make_sounds()

# The sounds the script makes candidates of, and the length of the stretch each one's
# loudness is taken over, in seconds: an eighth of a second, about what the ear takes to
# judge a short sound by - and for the alarm three seconds, the length of a burst of it.
BURST = 3.0
OVER = {"alarm_sound": BURST, "announcement_sound": 0.125, "success_chime": 0.125, "timer_beep": 0.125,
        "volume_beep": 0.125}
CANDIDATES = [(name, candidate.letter) for name in OVER for candidate in make_sounds.SOUNDS[name].candidates]

each_candidate = pytest.mark.parametrize("name, letter", CANDIDATES, ids=[f"{name} {letter}" for name, letter in CANDIDATES])
each_alarm = pytest.mark.parametrize("letter", [letter for name, letter in CANDIDATES if name == "alarm_sound"])


@functools.lru_cache(maxsize=None)
def _in_use(name):
    """The sound of that name in sounds/, which a candidate would replace: its form, and its samples (full scale is 1)."""
    with wave.open(os.path.join(SOUNDS, f"{name}.wav"), "rb") as handle:
        form = (handle.getframerate(), handle.getnchannels(), handle.getsampwidth())
        frames = handle.readframes(handle.getnframes())
    return form, np.frombuffer(frames, "<i2") / 32768


def _made(name, letter):
    """A candidate's samples, where full scale is 1."""
    return make_sounds.candidate(name, letter) / 32768


def _as_heard(samples):
    """
    A sound as the ear weighs it: A-weighted, the curve of a sound level meter, which turns
    down low notes. Worked out here apart from the script's own sum, so a slip in that one
    isn't checked against itself.
    """
    def curve(frequency):
        squared = np.asarray(frequency, dtype=np.float64) ** 2
        return (12194.217 ** 2 * squared ** 2) / ((squared + 20.598997 ** 2) * (squared + 12194.217 ** 2)
                                                   * np.sqrt((squared + 107.65265 ** 2) * (squared + 737.86223 ** 2)))

    weights = curve(np.fft.rfftfreq(len(samples), 1 / RATE)) / curve(1000.0)
    return np.fft.irfft(np.fft.rfft(samples) * weights, len(samples))


def _levels(samples, over, step):
    """The level in dB of every stretch of a sound so many seconds long, as heard, a step apart."""
    power = np.concatenate([[0.0], np.cumsum(_as_heard(samples) ** 2)])
    stretch = min(len(samples), int(round(over * RATE)))
    starts = np.arange(0, len(samples) - stretch + 1, int(round(step * RATE)))
    return 10 * np.log10(np.maximum((power[starts + stretch] - power[starts]) / stretch, 1e-12))


def _loudness(samples, over):
    """How loud a sound is: the level of its loudest stretch of that length."""
    return float(_levels(samples, over, over / 50).max())


@functools.lru_cache(maxsize=None)
def _loudness_in_use(name):
    """How loud the sound of that name in sounds/ is - worked out once, as the alarm's takes a while."""
    return _loudness(_in_use(name)[1], OVER[name])


def _chunks(data):
    """The chunks of a WAV file, in order: (kind, data) for each."""
    assert data[:4] == b"RIFF" and data[8:12] == b"WAVE"
    assert struct.unpack_from("<I", data, 4)[0] == len(data) - 8
    position, chunks = 12, []
    while position < len(data):
        kind, size = struct.unpack_from("<4sI", data, position)
        chunks.append((kind, data[position + 8:position + 8 + size]))
        position += 8 + size + size % 2
    return chunks


def test_each_sound_has_two_or_three_candidates_each_picked_by_a_letter():
    for name in OVER:
        letters = [candidate.letter for candidate in make_sounds.SOUNDS[name].candidates]
        assert letters in (["a", "b"], ["a", "b", "c"])
        # Each says in words what it is and why it suits its job, for the file written beside them.
        for candidate in make_sounds.SOUNDS[name].candidates:
            assert len(candidate.what) > 15 and len(candidate.why) > 15


def test_the_candidates_of_a_sound_are_different_sounds():
    for name in OVER:
        made = {zlib.crc32(make_sounds.candidate(name, candidate.letter).tobytes())
                for candidate in make_sounds.SOUNDS[name].candidates}
        assert len(made) == len(make_sounds.SOUNDS[name].candidates)


@each_candidate
def test_a_candidate_is_in_the_form_of_the_sound_it_replaces(name, letter):
    data = make_sounds.wav(make_sounds.candidate(name, letter), f"{name}.{letter}")
    with wave.open(io.BytesIO(data), "rb") as handle:
        form = (handle.getframerate(), handle.getnchannels(), handle.getsampwidth())
        frames = handle.getnframes()
    assert form == FORM == _in_use(name)[0]
    assert frames == len(make_sounds.candidate(name, letter))


@each_candidate
def test_a_candidate_is_as_long_as_the_sound_it_replaces(name, letter):
    # To within a twentieth of a second: the players wait for a sound to end before the next thing.
    assert abs(len(_made(name, letter)) - len(_in_use(name)[1])) / RATE <= 0.05


@each_candidate
def test_a_candidate_is_as_loud_as_the_sound_it_replaces(name, letter):
    # To within 1 dB, about the least change in loudness that can be heard, so the volumes
    # already set mean what they did.
    assert abs(_loudness(_made(name, letter), OVER[name]) - _loudness_in_use(name)) <= 1.0


@each_candidate
def test_a_candidate_never_clips(name, letter):
    # It stays 1 dB under full scale, which leaves room for a speaker at another rate to resample it.
    assert np.abs(_made(name, letter)).max() <= 10 ** (-1 / 20)


@each_candidate
def test_a_candidate_starts_and_ends_in_silence(name, letter):
    # A sound which began or ended part way up a wave would click.
    made = make_sounds.candidate(name, letter)
    assert int(np.abs(made[:RATE // 500]).max()) == 0
    assert int(np.abs(made[-RATE // 200:]).max()) == 0
    # And it isn't silence all through.
    assert int(np.abs(made).max()) > 1000


@each_candidate
def test_a_candidate_has_no_steady_offset(name, letter):
    # Its samples average out at nothing, to within two levels of the 65,536.
    assert abs(float(make_sounds.candidate(name, letter).mean())) <= 2.0


@each_candidate
def test_a_candidate_is_the_same_every_time_it_is_made(name, letter):
    # Made afresh twice, past the script's own memory of what it has made, and compared by
    # length and checksum: never the samples themselves, whose difference pytest would print.
    make = make_sounds.candidate.__wrapped__
    first, second = (make(name, letter).tobytes() for _ in range(2))
    assert (len(first), zlib.crc32(first)) == (len(second), zlib.crc32(second))


# The alarm is played in bursts of three seconds with a second between them, each cut from
# the sound where the last stopped, with no fade of the player's, and starting again from
# the sound's beginning past its end (Ringing._ring_alarm, Speaker._section). Nova makes the
# bursts louder itself as a cycle goes on.

@each_alarm
def test_the_alarm_is_silent_wherever_a_burst_is_cut(letter):
    # A burst of three seconds, or of any number of half seconds, begins and ends on a half
    # second of the sound, where a note in full flow would click.
    made = make_sounds.candidate("alarm_sound", letter)
    # A whole number of half seconds long, so the bursts still land on them once the sound
    # has started again from its beginning.
    assert len(made) % (RATE // 2) == 0
    around = RATE // 1000
    cuts = range(0, len(made) + 1, RATE // 2)
    assert max(int(np.abs(made[max(0, cut - around):cut + around]).max()) for cut in cuts) == 0


@each_alarm
def test_any_burst_of_the_alarm_is_as_loud_as_any_other(letter):
    # Every stretch of three seconds, a quarter of a second apart, the last ones running on
    # into the beginning: all within 1.5 dB. The first counts most, as each cycle begins with
    # it, quietly: a sound with a fade-in of its own would give a first burst nobody hears.
    made = _made("alarm_sound", letter)
    levels = _levels(np.concatenate([made, made[:int(BURST * RATE)]]), BURST, 0.25)
    assert len(levels) == len(made) // (RATE // 4) + 1
    assert float(levels.max() - levels.min()) <= 1.5


def test_a_file_says_which_candidate_it_is_and_that_the_script_made_it():
    # The sounds these replace said only that ffmpeg had converted them from something.
    data = make_sounds.wav(make_sounds.candidate("success_chime", "a"), "success_chime.a")
    chunks = _chunks(data)
    assert [kind for kind, _ in chunks] == [b"fmt ", b"LIST", b"data"]
    told = dict(chunks)[b"LIST"]
    assert told[:4] == b"INFO"
    assert b"INAM" in told and b"success_chime.a\x00" in told
    assert b"ISFT" in told and b"scripts/make_sounds.py\x00" in told


def test_the_speaker_can_read_a_file():
    # The speaker reads its sounds with soundfile, which must make the same of the file.
    soundfile = pytest.importorskip("soundfile")
    if not hasattr(soundfile, "read"):
        pytest.skip("soundfile is only stood in for here")
    made = make_sounds.candidate("volume_beep", "a")
    audio, rate = soundfile.read(io.BytesIO(make_sounds.wav(made, "volume_beep.a")), dtype="float32")
    assert rate == RATE and audio.shape == made.shape
    assert float(np.abs(audio - made / 32768).max()) < 1e-6


def test_a_sound_or_a_letter_there_isnt_is_refused_in_plain_words():
    with pytest.raises(ValueError, match="no sound called doorbell.*success_chime"):
        make_sounds.candidate("doorbell", "a")
    with pytest.raises(ValueError, match="no success_chime z.*a, b"):
        make_sounds.candidate("success_chime", "z")


def test_a_candidate_which_cant_be_that_loud_without_clipping_is_refused(monkeypatch):
    chime = make_sounds.SOUNDS["success_chime"]
    monkeypatch.setitem(make_sounds.SOUNDS, "success_chime", chime._replace(loud=3.0))
    with pytest.raises(ValueError, match="clipping"):
        make_sounds.candidate.__wrapped__("success_chime", "a")


def test_the_script_reads_no_file_and_needs_only_numpy():
    # The point of it: no sample of any recording, the sounds in use least of all, goes into
    # a sound it makes. So it imports nothing which reads audio, and opens files only to write.
    with open(SCRIPT, encoding="utf-8") as handle:
        tree = ast.parse(handle.read())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module.split(".")[0])
    assert imported <= {"functools", "math", "os", "struct", "sys", "typing", "numpy"}
    opened = [node for node in ast.walk(tree)
              if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", "")) == "open"]
    assert all(ast.literal_eval(call.args[1]) == "wb" for call in opened)
    # numpy can read files too.
    read = {"load", "loadtxt", "fromfile", "genfromtxt", "memmap"}
    assert not [node for node in ast.walk(tree) if isinstance(node, ast.Attribute) and node.attr in read]
