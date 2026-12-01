"""
Clean Compare Module
Tells whether a song file is the explicit recording or the edited one by lining it up with
Deezer's previews of each (decision 0044, section 1), and the rules which turn those
comparisons into a verdict.

A preview is 30 seconds of the song. It is lined up with the file at the offset where their
band energies agree best, then compared frame by frame: a file which is the preview's own
recording follows it at 0.97 or more throughout, while a censored copy shows gaps where the
swears were bleeped or cut. The numbers were set from a test on real songs on the brain on
1 Dec 2026 (seven songs, read-only), so the method is not to be changed without setting them
again.

The maths is pure numpy, and runs in a short-lived process at the lowest priority as the
listening does, so Nova's replies are never slowed:

    python -m voice_assistant.clean_compare

On stdin it takes one line of JSON - {"previews": [explicit_content_lyrics, ...],
"thresholds": {...}} - then the song and each preview in turn, each as a 4-byte
little-endian length and that many bytes of float32 samples at 16kHz. It answers with one
line of JSON: {"verdict": ..., "previews": [...]}, or {"error": ...} with a plain reason.
Decoding the audio is the caller's, as listener.decode does.
"""

import json
import logging
import os
import shutil
import struct
import subprocess
import sys
import traceback
from dataclasses import asdict, dataclass, field
from typing import BinaryIO, List, Optional, Tuple

import numpy as np

# Logger setup
logger = logging.getLogger(__name__)

# The sample rate everything is decoded to, and how the frames are cut from it: 1024 samples
# every 320, so a frame is 20 ms apart.
RATE = 16000
HOP = 320
NFFT = 1024

# The band energies are taken in 40 bands spaced evenly on a log scale, from bin 3 (47 Hz)
# up. Where the low ones would be less than a bin wide they merge, so there can be fewer.
EDGES = np.unique(np.geomspace(3, NFFT // 2, 41).astype(int))

# Frames per chunk of the spectrum taken at once: 2000 is some 20 MB, where a six minute song
# whole would be several hundred.
CHUNK = 2000

# Frames the similarity is smoothed over, so one odd frame is not a gap.
SMOOTHING = 10

# The thresholds where config.yaml's clean_check section gives none.
SAME = 0.93
GAP = 0.15
GAP_SECONDS = 0.16
LOWEST = 0.85

# Seconds the worker has, by default, to answer. A song takes a few seconds on the brain.
TIMEOUT = 120


class CompareError(Exception):
    """The comparison couldn't be made. Its message is the reason, plain enough to be said."""


@dataclass
class Thresholds:
    """What makes two recordings the same, and a match for each other."""
    same: float = SAME  # Median similarity at least this is the same recording.
    gap: float = GAP  # A frame this far under the median is part of a gap.
    gap_seconds: float = GAP_SECONDS  # A run of frames this long is a gap.
    lowest: float = LOWEST  # The 1st percentile of similarity at least this, or it differs.

    @classmethod
    def from_config(cls, config) -> "Thresholds":
        """
        Reads the thresholds from the settings as they are now.

        Args:
            config: Nova's Config, with a clean_check section.

        Returns:
            The thresholds, with the defaults for any setting the section lacks or leaves blank.
        """
        section = config.section("clean_check")

        def setting(name, default):
            value = section.get(name)
            return default if value is None else value

        return cls(same=setting("compare_same", SAME), gap=setting("compare_gap", GAP),
                   gap_seconds=setting("compare_gap_seconds", GAP_SECONDS),
                   lowest=setting("compare_lowest", LOWEST))


@dataclass
class Comparison:
    """A preview lined up with a song."""
    offset: float  # Seconds into the song where the preview starts.
    median: float  # Median smoothed similarity.
    p1: float  # Its 1st percentile.
    gaps: List[Tuple[float, float]] = field(default_factory=list)  # (start, length) in seconds of the preview.
    same_recording: bool = False
    matches: bool = False
    differs: bool = False


def features(samples: np.ndarray) -> np.ndarray:
    """
    The log energy in each band, for every frame of some audio.

    Args:
        samples: Float32 mono samples at 16kHz.

    Returns:
        An array of frames by bands. Empty (no frames) where the audio is under one frame long.
    """
    samples = np.asarray(samples, dtype=np.float32)
    bands = len(EDGES) - 1
    count = 1 + (len(samples) - NFFT) // HOP if len(samples) >= NFFT else 0
    out = np.empty((count, bands), dtype=np.float32)
    window = np.hanning(NFFT).astype(np.float32)
    for first in range(0, count, CHUNK):
        last = min(first + CHUNK, count)
        # Views into the samples, not copies: only the chunk's windowed frames are made.
        frames = np.lib.stride_tricks.sliding_window_view(samples[first * HOP:(last - 1) * HOP + NFFT], NFFT)[::HOP]
        spectrum = np.abs(np.fft.rfft(frames * window, axis=1)) ** 2
        for band in range(bands):
            out[first:last, band] = np.log(spectrum[:, EDGES[band]:EDGES[band + 1]].sum(axis=1) + 1e-8)
    return out


def _align(song: np.ndarray, preview: np.ndarray) -> int:
    """
    The frame of the song where the preview starts best: each band is z-scored over time and
    the bands' cross-correlations are added, found with an FFT.
    """
    if len(song) < len(preview):
        return 0
    a = (song - song.mean(0)) / (song.std(0) + 1e-6)
    b = (preview - preview.mean(0)) / (preview.std(0) + 1e-6)
    size = 1 << (len(a) + len(b) - 1).bit_length()
    correlation = np.fft.irfft(np.fft.rfft(a, size, axis=0) * np.conj(np.fft.rfft(b, size, axis=0)),
                               size, axis=0).sum(axis=1)
    return int(np.argmax(correlation[:len(a) - len(b) + 1]))


def _unit(frames: np.ndarray) -> np.ndarray:
    """Each frame's band vector with its mean taken off, and scaled to length 1."""
    frames = frames - frames.mean(1, keepdims=True)
    return frames / (np.linalg.norm(frames, axis=1, keepdims=True) + 1e-8)


def compare(song: np.ndarray, preview: np.ndarray, thresholds: Optional[Thresholds] = None) -> Comparison:
    """
    Lines a preview up with a song and compares them frame by frame.

    Args:
        song: The song's features.
        preview: The preview's features.
        thresholds: What the same recording and a match are, or None for the defaults.

    Returns:
        Where the preview starts in the song, how alike they are, the gaps in it (runs of
        frames more than thresholds.gap under the median, at least thresholds.gap_seconds
        long) and whether it is the same recording, a match, or differs. All false if either
        is under a second of frames.
    """
    thresholds = thresholds or Thresholds()
    if len(song) < SMOOTHING or len(preview) < SMOOTHING:
        return Comparison(0.0, 0.0, 0.0)
    offset = _align(song, preview)
    s = _unit(song[offset:offset + len(preview)])
    p = _unit(preview[:len(s)])
    smooth = np.convolve((s * p).sum(1), np.ones(SMOOTHING) / SMOOTHING, mode="same")
    median = float(np.median(smooth))
    # Frames in a gap: 0.16 s is 8 of them. The small allowance keeps 0.16 * 50 from rounding up to 9.
    shortest = max(1, int(np.ceil(thresholds.gap_seconds * RATE / HOP - 1e-6)))
    low = smooth < median - thresholds.gap
    gaps = []
    i = 0
    while i < len(low):
        if low[i]:
            j = i
            while j < len(low) and low[j]:
                j += 1
            if j - i >= shortest:
                gaps.append((round(i * HOP / RATE, 1), round((j - i) * HOP / RATE, 2)))
            i = j
        else:
            i += 1
    p1 = float(np.percentile(smooth, 1))
    same = median >= thresholds.same
    matches = same and not gaps and p1 >= thresholds.lowest
    return Comparison(offset=offset * HOP / RATE, median=median, p1=p1, gaps=gaps,
                      same_recording=same, matches=matches, differs=same and not matches)


def verdict(results: List[Tuple[int, Comparison]]) -> Optional[str]:
    """
    What the comparisons with a song's releases say it is.

    Args:
        results: For each release of the song, its explicit_content_lyrics (1 explicit,
            3 edited, anything else not counted) and how the file compared with its preview.

    Returns:
        "explicit" when it matches an explicit release and differs from an edited one (and
        matches none); "clean" when it matches an edited release and no explicit one, or
        differs from an explicit release and matches none; else None, which says nothing
        (no releases, nothing the same recording, or only an explicit release it matches,
        whose preview may hold no swear).
    """
    explicit = [result for kind, result in results if kind == 1]
    edited = [result for kind, result in results if kind == 3]
    if any(result.matches for result in explicit):
        if not any(result.matches for result in edited) and any(result.differs for result in edited):
            return "explicit"
        return None
    if any(result.matches for result in edited):
        return "clean"
    if any(result.differs for result in explicit):
        return "clean"
    return None


def _read(reader: BinaryIO, size: int) -> Optional[bytes]:
    """Exactly size bytes, or None if the input ends first."""
    data = bytearray()
    while len(data) < size:
        piece = reader.read(size - len(data))
        if not piece:
            return None
        data += piece
    return bytes(data)


def _read_samples(reader: BinaryIO) -> np.ndarray:
    """One length-prefixed block of float32 samples."""
    header = _read(reader, 4)
    data = _read(reader, struct.unpack("<I", header)[0]) if header else None
    if data is None or len(data) % 4:
        raise ValueError("the samples were cut short")
    return np.frombuffer(data, dtype="<f4")


def serve(reader: BinaryIO, writer: BinaryIO):
    """
    Answers the one request on the input, then returns.

    Args:
        reader: Where the request comes from.
        writer: Where the answer goes.
    """
    try:
        request = json.loads(reader.readline())
        kinds = [int(kind) for kind in request["previews"]]
        thresholds = Thresholds(**request.get("thresholds", {}))
        song = features(_read_samples(reader))
        results = [(kind, compare(song, features(_read_samples(reader)), thresholds)) for kind in kinds]
        answer = {"verdict": verdict(results),
                  "previews": [dict(asdict(result), explicit_content_lyrics=kind) for kind, result in results]}
    except Exception:
        # The detail is for the log; the reason goes back to Nova, which may say it.
        traceback.print_exc(file=sys.stderr)
        sys.stderr.flush()
        answer = {"error": "couldn't compare the song"}
    writer.write(json.dumps(answer).encode() + b"\n")
    writer.flush()


def main():
    # Nova starts this under "nice -n 19" too, but it may not have nice to hand.
    try:
        os.nice(19)
    except OSError:
        pass
    # The answer has stdout to itself, as the listening worker's does.
    answer = os.fdopen(os.dup(1), "wb")
    os.dup2(2, 1)
    sys.stdout = sys.stderr
    serve(sys.stdin.buffer, answer)


def run(song: np.ndarray, previews: List[Tuple[int, np.ndarray]], thresholds: Optional[Thresholds] = None,
        timeout: float = TIMEOUT) -> dict:
    """
    Compares a song with its releases' previews in a process at the lowest priority.

    Args:
        song: The song, float32 mono at 16kHz.
        previews: Each release's explicit_content_lyrics and its preview, decoded the same.
        thresholds: What the same recording and a match are, or None for the defaults.
        timeout: Seconds the process has to answer.

    Returns:
        The answer as the worker gives it: {"verdict": "explicit", "clean" or None, "previews":
        [{"explicit_content_lyrics", "offset", "median", "p1", "gaps", "same_recording",
        "matches", "differs"}, ...]} in the order given.

    Raises:
        CompareError: The process couldn't run, ran out of time or gave no usable answer.
    """
    request = {"previews": [kind for kind, _ in previews], "thresholds": asdict(thresholds or Thresholds())}
    parts = [json.dumps(request).encode() + b"\n"]
    for samples in [song] + [samples for _, samples in previews]:
        data = np.asarray(samples, dtype="<f4").tobytes()
        parts.append(struct.pack("<I", len(data)) + data)
    command = [sys.executable, "-m", "voice_assistant.clean_compare"]
    nice = shutil.which("nice")
    if nice:
        command = [nice, "-n", "19"] + command
    try:
        done = subprocess.run(command, input=b"".join(parts), capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        logger.warning(f"Couldn't compare a song with its previews: {type(e).__name__}")
        raise CompareError("couldn't compare the song") from e
    try:
        answer = json.loads(done.stdout)
    except ValueError:
        answer = None
    if done.returncode or not isinstance(answer, dict) or "verdict" not in answer:
        logger.warning(f"The comparison failed: {done.stderr[-2000:].decode(errors='replace').strip()}")
        raise CompareError("couldn't compare the song")
    return answer


if __name__ == "__main__":
    main()
