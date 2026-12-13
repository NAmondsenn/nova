"""
Clean Compare Test
Checks how a song is lined up with a preview of it and judged the explicit or the edited
recording (decision 0044, section 1), on a few seconds of made-up audio: noise bursts and
tones standing in for a song, so nothing real is read and little processor is used.
"""

import io
import json
import struct

import numpy as np
import pytest

from voice_assistant import clean_compare, listener
from voice_assistant.clean_compare import Comparison, Thresholds, compare, features, verdict
from voice_assistant.paths import PROJECT_DIRECTORY

RATE = clean_compare.RATE


def _song(seconds=40, seed=1):
    # A tone which moves and bursts of noise, so every moment sounds unlike the last.
    rng = np.random.default_rng(seed)
    t = np.arange(seconds * RATE) / RATE
    sound = 0.3 * np.sin(2 * np.pi * (300 + 150 * np.sin(2 * np.pi * 0.7 * t)) * t)
    for start in rng.uniform(0, seconds - 0.3, 3 * seconds):
        i = int(start * RATE)
        sound[i:i + 2400] += rng.normal(0, 0.4, 2400) * np.hanning(2400)
    return sound.astype(np.float32)


def _cut(samples, spans):
    # The samples with each span of (start, seconds) silenced, as a censor does.
    out = samples.copy()
    for start, length in spans:
        out[int(start * RATE):int((start + length) * RATE)] = 0
    return out


SONG = _song()
# 30 seconds, like a Deezer preview: the smoothing thins at a preview's two ends, which a shorter one
# would be mostly made of.
SLICE = SONG[3 * RATE:33 * RATE]


def test_a_slice_of_the_song_matches_at_its_offset():
    result = compare(features(SONG), features(SLICE))
    assert result.offset == pytest.approx(3.0, abs=0.05)
    assert result.median > 0.97 and result.gaps == []
    assert (result.same_recording, result.matches, result.differs) == (True, True, False)


def test_short_silences_cut_into_the_slice_are_gaps_and_it_differs():
    edited = _cut(SLICE, [(1.0, 0.3), (3.5, 0.3)])
    result = compare(features(SONG), features(edited))
    assert result.same_recording and result.differs and not result.matches
    assert len(result.gaps) == 2
    assert [start for start, _ in result.gaps] == [pytest.approx(1.0, abs=0.3), pytest.approx(3.5, abs=0.3)]
    assert all(length >= 0.16 for _, length in result.gaps)


def test_an_unrelated_signal_is_not_the_same_recording():
    result = compare(features(SONG), features(_song(30, seed=9)))
    assert not result.same_recording and not result.matches and not result.differs


def test_the_thresholds_decide_what_a_match_is():
    edited = _cut(SLICE, [(1.0, 0.3)])
    assert not compare(features(SONG), features(edited)).matches
    # A longer shortest gap than the cut leaves it unnoticed, and the lowest point decides.
    lenient = Thresholds(gap_seconds=2.0, lowest=0.0)
    assert compare(features(SONG), features(edited), lenient).matches


def test_audio_under_a_frame_has_no_features_and_compares_as_nothing():
    assert features(np.zeros(500, dtype=np.float32)).shape[0] == 0
    result = compare(features(np.zeros(500, dtype=np.float32)), features(SLICE))
    assert (result.same_recording, result.matches, result.differs) == (False, False, False)


def test_features_match_the_frames_taken_whole():
    # In chunks, as a long song is, the frames are the same as taken in one go.
    x = _song(5, seed=3)
    whole = features(x)
    old = clean_compare.CHUNK
    clean_compare.CHUNK = 100
    try:
        chunked = features(x)
    finally:
        clean_compare.CHUNK = old
    assert whole.shape == chunked.shape == (1 + (len(x) - 1024) // 320, len(clean_compare.EDGES) - 1)
    assert np.allclose(whole, chunked)


def _r(kind):
    # How one preview compared: "M" matches; "G" the same recording with gaps; "L" the same recording with no
    # gap but a low lowest point (a remaster); "R" related (median 0.90) but not the same recording, as In My
    # Feelings is to its edit; "N" another song of the same length (median 0.3).
    if kind == "M":
        return Comparison(0.0, 0.98, 0.95, same_recording=True, matches=True, related=True)
    if kind == "G":
        return Comparison(0.0, 0.95, 0.5, [(1.0, 0.3)], same_recording=True, differs=True, gapped=True, related=True)
    if kind == "L":
        return Comparison(0.0, 0.95, 0.6, same_recording=True, differs=True, related=True)
    if kind == "R":
        return Comparison(0.0, 0.90, 0.5, related=True)
    return Comparison(0.0, 0.3, 0.0)


@pytest.mark.parametrize("results, expected", [
    ([(1, "M"), (3, "R")], "explicit"),             # In My Feelings: the edit is the same song at 0.90, no gaps.
    ([(1, "M"), (3, "G")], "explicit"),
    ([(1, "M"), (3, "L")], "explicit"),
    ([(1, "M"), (1, "G"), (3, "R")], "explicit"),
    ([(1, "M")], None),                              # Only the explicit release: its preview may hold no swear.
    ([(1, "M"), (3, "M")], None),                    # Both match: the preview has nothing to tell them by.
    ([(1, "M"), (3, "N")], None),                    # The edited one is a different song: nothing to say.
    ([(1, "M"), (3, "M"), (3, "G")], None),
    ([(3, "M")], None),                              # Matching an edit alone is never clean without explicit evidence.
    ([(3, "M"), (1, "N")], None),
    ([(3, "M"), (1, "G")], "clean"),
    ([(3, "M"), (1, "L")], "clean"),
    ([(3, "M"), (1, "R")], "clean"),
    ([(1, "G")], "clean"),                           # Gaps against an explicit release are the censor's.
    ([(1, "G"), (3, "N")], "clean"),
    ([(1, "G"), (3, "G")], None),                    # Ice Melts: neither release is the file, so it is another cut.
    ([(1, "G"), (3, "L")], None),
    ([(1, "G"), (3, "R")], None),
    ([(1, "G"), (3, "M")], "clean"),
    ([(1, "G"), (3, "M"), (3, "G")], "clean"),       # An edit matching is still the evidence.
    ([(1, "L")], None),                              # A remaster's low point alone is not clean.
    ([(1, "R")], None),
    ([(1, "N"), (3, "N")], None),
    ([], None),
    ([(0, "M"), (0, "G"), (2, "M")], None),         # Releases with nothing to censor say nothing.
])
def test_the_verdict_follows_the_rules(results, expected):
    assert verdict([(kind, _r(how)) for kind, how in results]) == expected


def test_a_gap_makes_a_preview_gapped_and_median_makes_it_related():
    gapped = compare(features(SONG), features(_cut(SLICE, [(1.0, 0.3)])))
    assert gapped.gapped and gapped.related
    assert compare(features(SONG), features(SLICE), Thresholds(related=1.5)).related is False
    assert not compare(features(SONG), features(SLICE)).gapped


class Section:
    def __init__(self, values):
        self.values = values

    def section(self, name):
        assert name == "clean_check"
        return self.values


def test_the_thresholds_are_the_settings_or_the_defaults():
    assert Thresholds.from_config(Section({})) == Thresholds(0.93, 0.15, 0.16, 0.85, 0.85)
    assert Thresholds.from_config(Section({"compare_same": 0.9, "compare_gap": None, "compare_lowest": 0.5,
                                           "compare_gap_seconds": 0.3,
                                           "compare_related": 0.7})) == Thresholds(0.9, 0.15, 0.3, 0.5, 0.7)


def _block(samples):
    data = np.asarray(samples, dtype="<f4").tobytes()
    return struct.pack("<I", len(data)) + data


def _request(kinds, *audio, thresholds=None):
    head = {"previews": kinds}
    if thresholds is not None:
        head["thresholds"] = thresholds
    return io.BytesIO(json.dumps(head).encode() + b"\n" + b"".join(_block(a) for a in audio))


def test_the_worker_answers_with_the_verdict_and_each_previews_numbers():
    edited = _cut(SLICE, [(1.0, 0.3), (3.5, 0.3)])
    out = io.BytesIO()
    clean_compare.serve(_request([1, 3], SONG, SLICE, edited), out)
    answer = json.loads(out.getvalue())
    assert answer["verdict"] == "explicit"
    explicit, clean = answer["previews"]
    assert explicit["explicit_content_lyrics"] == 1 and explicit["matches"] is True
    assert clean["explicit_content_lyrics"] == 3 and clean["differs"] is True and len(clean["gaps"]) == 2
    assert set(explicit) == {"explicit_content_lyrics", "offset", "median", "p1", "gaps", "same_recording",
                             "matches", "differs", "gapped", "related"}


def test_the_worker_reads_the_thresholds_it_is_sent():
    out = io.BytesIO()
    clean_compare.serve(_request([1], SONG, SLICE, thresholds={"same": 1.5}), out)
    answer = json.loads(out.getvalue())
    assert answer["previews"][0]["same_recording"] is False and answer["verdict"] is None


def test_the_worker_gives_a_plain_error_for_a_cut_short_request():
    out = io.BytesIO()
    clean_compare.serve(_request([1, 3], SONG, SLICE), out)
    assert json.loads(out.getvalue()) == {"error": "couldn't compare the song"}
    out = io.BytesIO()
    clean_compare.serve(io.BytesIO(b"not json\n"), out)
    assert json.loads(out.getvalue()) == {"error": "couldn't compare the song"}


class FakeWorker:
    """Stands in for the worker process: notes each write it's given, and answers as serve would."""

    def __init__(self, command, stdin, stdout, stderr, **more):
        self.command = command
        # What else it was started with: its environment and folder.
        self.more = more
        self.writes = []
        self.closed = False
        self.stdin = self
        self.returncode = 0
        self.killed = False

    def write(self, data):
        self.writes.append(bytes(data))

    def close(self):
        self.closed = True

    def kill(self):
        self.killed = True

    def communicate(self, timeout=None):
        out = io.BytesIO()
        clean_compare.serve(io.BytesIO(b"".join(self.writes)), out)
        return out.getvalue(), b""


def test_run_streams_the_blocks_to_the_worker_under_nice_and_returns_its_answer(monkeypatch):
    seen = {}

    def popen(command, stdin, stdout, stderr, **more):
        seen["worker"] = FakeWorker(command, stdin, stdout, stderr, **more)
        return seen["worker"]

    monkeypatch.setattr(clean_compare.subprocess, "Popen", popen)
    monkeypatch.setattr(clean_compare.shutil, "which", lambda name: "/usr/bin/nice")
    answer = clean_compare.run(SONG, [(1, SLICE)], timeout=5)
    worker = seen["worker"]
    assert worker.command[:3] == ["/usr/bin/nice", "-n", "19"]
    assert worker.command[-2:] == ["-m", "voice_assistant.clean_compare"]
    # The request line, then each block's length and its samples, one write each: never joined into one.
    assert len(worker.writes) == 1 + 2 * 2 and worker.closed
    assert max(len(write) for write in worker.writes) == SONG.nbytes
    assert answer["verdict"] is None and answer["previews"][0]["matches"] is True


def test_the_comparing_process_gets_none_of_novas_keys_and_starts_from_novas_folder(monkeypatch):
    # It handles previews from the internet: a hole in it mustn't reach Claude's key or Navidrome's password.
    monkeypatch.setenv("NAVIDROME_PASSWORD", "not for the worker")
    monkeypatch.setenv("LANG", "en_GB.UTF-8")
    seen = {}

    def popen(command, **kwargs):
        seen["worker"] = FakeWorker(command, **kwargs)
        return seen["worker"]

    monkeypatch.setattr(clean_compare.subprocess, "Popen", popen)
    clean_compare.run(SONG, [(1, SLICE)], timeout=5)

    environment = seen["worker"].more.get("env")
    assert environment is not None and "NAVIDROME_PASSWORD" not in environment
    assert set(environment) <= set(listener.WORKER_ENVIRONMENT) and environment["LANG"] == "en_GB.UTF-8"
    # For "-m voice_assistant.clean_compare", wherever the brain was started from.
    assert seen["worker"].more.get("cwd") == PROJECT_DIRECTORY


@pytest.mark.parametrize("failure", ["timeout", "oserror", "badreturn", "noanswer", "error"])
def test_run_raises_a_plain_error_when_the_worker_fails(monkeypatch, failure):
    class Worker(FakeWorker):
        def communicate(self, timeout=None):
            if failure == "timeout" and not self.killed:
                raise clean_compare.subprocess.TimeoutExpired(self.command, 1)
            self.returncode = 1 if failure == "badreturn" else 0
            return (b"garbage" if failure == "noanswer" else b'{"error": "x"}\n'), b"trace"

    def popen(command, **kwargs):
        if failure == "oserror":
            raise OSError("no python")
        return Worker(command, **kwargs)

    monkeypatch.setattr(clean_compare.subprocess, "Popen", popen)
    with pytest.raises(clean_compare.CompareError, match="couldn't compare the song"):
        clean_compare.run(SONG, [(1, SLICE)])


def _hush(samples, spans, seed, colour):
    # Each span replaced by the faint noise of an encoder's floor, about 80 dB down: different in every file
    # (its own seed, and a duller or brighter colour), as the same silence is in a song and its preview.
    out = samples.copy()
    rng = np.random.default_rng(seed)
    for start, length in spans:
        n = int(length * RATE)
        noise = rng.normal(0, 1e-4, n + 16)
        out[int(start * RATE):int(start * RATE) + n] = np.convolve(noise, colour, mode="valid")[:n]
    return out


def test_a_silence_in_both_the_song_and_the_preview_is_not_a_gap():
    quiet = [(4.0, 0.4), (6.5, 0.4)]
    song = _hush(SONG, quiet, 1, np.ones(8) / 8)
    preview = _hush(SONG, quiet, 2, np.array([1.0, -1.0]) / 2)[3 * RATE:33 * RATE]
    result = compare(features(song), features(preview))
    assert result.gaps == [] and result.matches


def test_a_silence_in_only_the_preview_is_still_a_gap():
    result = compare(features(SONG), features(_cut(SLICE, [(1.0, 0.4)])))
    assert len(result.gaps) == 1 and result.differs


def test_the_real_worker_process_answers_over_its_pipes():
    # Not faked: python -m voice_assistant.clean_compare, run as run() runs it, on two seconds of audio.
    song = SONG[:2 * RATE]
    answer = clean_compare.run(song, [(1, song[RATE // 2:])], timeout=60)
    # Too short to match (the smoothing thins at the ends), but plainly the same recording at the right place.
    preview = answer["previews"][0]
    assert answer["verdict"] is None and preview["explicit_content_lyrics"] == 1
    assert preview["same_recording"] is True and preview["offset"] == pytest.approx(0.5, abs=0.05)
