#!/usr/bin/env python3
"""
Train Voice Check
Trains Nova's voice check - a check that it's you saying the wake word, to tell you from a
film - on what scripts/record_wake_samples.py recorded and on the wake clips the
satellite kept, and saves it where the satellite loads it from. Run it on the Pi:

    venv/bin/python scripts/train_voice_check.py
    systemctl --user restart nova-satellite

It learns from the wake word model's own features, 80ms at a time, as Nova hears them,
each file after 2 seconds of silence:

    you            the moments scoring 0.5 or more, of each recording in
                   wake/hey_nova and each clip marked pos
    not you        every moment of each recording in wake/not_hey_nova and each
                   clip marked neg

The labels file, ~/.local/share/nova/voice-samples/wake/labels.txt beside the clips
unless another is given, says what each clip in wake/clips was, one to a line - its file
name, then pos (you, asking Nova something), neg (it woke with nobody talking to it) or
drop (not sure, so left out). Clips which aren't listed are left out too. It's kept out of
the repository's checkout, which is public, as it says when you talked to Nova at home.
Each clip is named for when it woke Nova and how sure the wake word was - for example:

    20261101-191502-0.81.wav pos
    20261101-203317-0.66.wav neg

Before training on everything, it says how the check does on clips it hasn't learnt
from: --rounds times, a quarter of each kind of clip is held back and the rest trained
on, and a held-back clip counts as kept if any moment of it the wake model scored 0.5
or more passes the check - at 0.2, 0.3 and 0.5, the settings worth choosing between, and
at the satellite's own setting if it's another. A clip with no such moment when it's
scored again is counted on its own line. The
recordings are always trained on, and each run gives the same results as the last.
Then it trains on everything and saves the check, readable by you only, as
~/.local/share/nova/voice_check.json, keeping the one before as voice_check.json.previous
and the one before that as voice_check.json.previous-2 - and the last one saved without
--force as voice_check.json.passed, however many forced ones come after it.
The satellite loads it when it starts - any start, so a check which kept under 90% of the
held-back requests isn't saved at all, unless --force says to. That is judged at how sure
the check must be as the settings page last told the satellite, which it keeps - or at 0.2,
Nova's default, if it was never told, or the check is switched off - and it says which.

It deletes nothing. Once you're happy with the check, the recordings and the clips can
be deleted, and wake_clips.keep switched back off.
"""

import argparse
import os
import sys
import wave
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

# Add the project root to the path so the voice_assistant package imports work no
# matter where the script is run from, and this folder so record_wake_samples imports too.
PROJECT_DIRECTORY = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_DIRECTORY)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from record_wake_samples import HEY_NOVA_FOLDER, MIN_SCORE, NOT_HEY_NOVA_FOLDER, RATE
from voice_assistant import paths, storage, voice_check, wake_clips

# Where record_wake_samples.py and the satellite keep what's trained on.
WAKE_FOLDER = os.path.dirname(wake_clips.FOLDER)
CLIPS_FOLDER = os.path.basename(wake_clips.FOLDER)

# The labels file, unless another is given - beside the clips it labels.
LABELS_FILE = os.path.join(WAKE_FOLDER, "labels.txt")

LABELS = ("pos", "neg", "drop")

# How many times clips are held back to say how the check does. Each round trains it
# again, so more is slower; 20 is what the trial on the Pi did.
ROUNDS = 20

# The settings the held-back results are given at - from letting every one of the
# user's requests through in the trial (0.2) to stopping the most false wakes (0.5).
SETTINGS = (0.2, 0.3, 0.5)

# The share of the held-back requests a check must keep to be saved, without --force, at
# the setting the satellite would use it at (see guard_setting). A labels file with pos and
# neg swapped keeps none, and the satellite would load it at its next restart of any kind -
# a reboot, the watchdog - and stop the user. The trial's kept all 140.
KEEP_AT_LEAST = 0.9

# Where the satellite keeps what the brain last sent it - fallback.StateCopy's file, not
# imported from there as that would load the speaker - the voice check's setting among it.
STATE_FILE = os.path.join(paths.DATA_DIR, "satellite_state.json")

# openWakeWord works through audio 80ms at a time - wake_word.py's CHUNK_SAMPLES, which
# isn't imported, so this file needn't load openWakeWord for --help or its tests.
CHUNK_SAMPLES = 1280

# Seconds of silence the model hears after a reset, before each file. A reset leaves it
# remembering random noise, which the next second or so of features would be partly
# made of - and different every run - while the satellite has always heard the room
# for a couple of seconds before anything can wake it. 2 seconds clears it all, as
# openWakeWord's own predict_clip pads a clip with silence.
LEAD_IN_SECONDS = 2

# Each 80ms of a file: the wake word model's score, and its features for that moment.
Steps = List[Tuple[float, np.ndarray]]


def guard_setting(state_path: str = STATE_FILE) -> Tuple[float, str]:
    """
    The setting a check is judged at before it's saved: how sure it must be as the settings
    page last told the satellite, which it keeps - or Nova's default if it was never told,
    or the check is switched off there (0, at which every check would pass).

    Args:
        state_path: The satellite's saved state.

    Returns:
        The setting, and a sentence saying which it is, for the user.
    """
    try:
        kept = (storage.load_json(state_path, {}) or {}).get("voice_check")
    except (OSError, ValueError, AttributeError):
        # Unreadable, the satellite takes it for nothing said too.
        kept = None
    if not voice_check.is_threshold(kept):
        why = "the brain hasn't told this satellite a setting yet"
    elif not kept:
        why = "the settings page has the check switched off"
    else:
        return kept, f"Judging the check at {kept}, how sure it must be as the settings page last told this satellite."
    default = voice_check.DEFAULT_THRESHOLD
    return default, f"Judging the check at {default}, Nova's default, as {why}."


def read_labels(path: str) -> Dict[str, str]:
    """
    Reads the labels file.

    Args:
        path: The file, a clip's file name and its label to a line. Blank lines are skipped.

    Returns:
        Each clip's label, by its file name.

    Raises:
        ValueError: A line isn't a name and one of LABELS, or a clip's listed twice.
        OSError: The file couldn't be read.
    """
    labels = {}
    with open(path) as file:
        for number, line in enumerate(file, start=1):
            parts = line.split()
            if not parts:
                continue
            if len(parts) != 2 or parts[1] not in LABELS:
                raise ValueError(f"line {number} of {path} isn't a clip's file name and one of "
                                 f"{', '.join(LABELS)}: {line.strip()!r}")
            name, label = parts
            if name in labels:
                raise ValueError(f"{name} is listed twice in {path}")
            labels[name] = label
    return labels


def read_wav(path: str) -> np.ndarray:
    """
    Reads a recording or a clip, as both scripts that make them write them.

    Args:
        path: A 16-bit mono WAV file at 16kHz.

    Returns:
        Its samples as 16-bit integers, which is what the wake word model is given.

    Raises:
        ValueError: It's in another format.
        OSError: It couldn't be read.
    """
    with wave.open(path) as file:
        if (file.getnchannels(), file.getsampwidth(), file.getframerate()) != (1, 2, RATE):
            raise ValueError(f"{path} isn't 16-bit mono at {RATE}Hz")
        return np.frombuffer(file.readframes(file.getnframes()), dtype=np.int16)


def steps(audio: np.ndarray, model, key: str) -> Steps:
    """
    Scores a file as the satellite listens, 80ms at a time from a model which has been
    reset and then heard LEAD_IN_SECONDS of silence, keeping the features of each
    moment - what the satellite scores the check on.

    Args:
        audio: 16-bit samples at 16kHz.
        model: The openWakeWord model.
        key: The wake word model's name in what it predicts.

    Returns:
        The score and features of each whole 80ms. A part left over at the end isn't
        scored, as openWakeWord's own training leaves it.
    """
    model.reset()
    silence = np.zeros(CHUNK_SAMPLES, dtype=np.int16)
    for _ in range(LEAD_IN_SECONDS * RATE // CHUNK_SAMPLES):
        model.predict(silence)
    found = []
    for start in range(0, len(audio) - CHUNK_SAMPLES + 1, CHUNK_SAMPLES):
        score = float(model.predict(audio[start:start + CHUNK_SAMPLES]).get(key, 0))
        features = model.preprocessor.get_features(model.model_inputs[key])
        found.append((score, features[0]))
    return found


def training_set(positives: List[Steps], negatives: List[Steps]) -> Tuple[np.ndarray, np.ndarray]:
    """
    What the check is trained on: the moments of the user's files the wake model scored
    MIN_SCORE or more - the rest of each is the room before and after "Hey Nova" - and
    every moment of the others, since a film can sound like anything.

    Args:
        positives: The steps of each of the user's files.
        negatives: The steps of each of the others.

    Returns:
        The features of each moment, and 1 for each of the user's and 0 for the others'.

    Raises:
        ValueError: There are none of either.
    """
    yes = [features for found in positives for score, features in found if score >= MIN_SCORE]
    no = [features for found in negatives for _, features in found]
    if not yes:
        raise ValueError(f"no moment of a wake word recording or a pos clip scored {MIN_SCORE} or "
                         f"more, so there's nothing of your voice to learn from")
    if not no:
        raise ValueError("there are no other sounds to learn from")
    return np.array(yes + no), np.array([1] * len(yes) + [0] * len(no))


def best_check_score(pipeline, found: Steps) -> Optional[float]:
    """
    The check's best score for a clip, on the moments of it the wake model scored
    MIN_SCORE or more - the ones which could have woken Nova.

    Args:
        pipeline: A trained check, as openWakeWord's trainer gives it.
        found: The clip's steps.

    Returns:
        The best, or None if no moment reached MIN_SCORE.
    """
    moments = [features for score, features in found if score >= MIN_SCORE]
    if not moments:
        return None
    return float(np.max(pipeline.predict_proba(np.array(moments))[:, 1]))


def _share(count: int, total: int, things: str) -> str:
    """For example "6 of 7 requests (86%)"."""
    return f"{count} of {total} {things}" + (f" ({round(100 * count / total)}%)" if total else "")


def held_back(recordings: Tuple[List[Steps], List[Steps]], requests: List[Steps], false_wakes: List[Steps],
              rounds: int, fit: Callable, show: Callable[[str], None], guard: float) -> Tuple[int, int]:
    """
    Says how the check does on clips it hasn't learnt from, holding back a quarter of
    each kind of clip a number of times, at each of SETTINGS and the guard's. A held-back clip with no
    moment at MIN_SCORE or more, scored again from silence, couldn't have woken Nova
    whatever the check said, so it's counted on its own rather than as kept or stopped.

    Args:
        recordings: The steps of the "Hey Nova" recordings and of the others, always trained on.
        requests: The steps of each clip marked pos.
        false_wakes: The steps of each clip marked neg.
        rounds: How many times.
        fit: openWakeWord's train_verifier_model.
        show: Shows the user a line.
        guard: The setting the check is judged at - see guard_setting.

    Returns:
        How many held-back requests were kept at the guard's setting, and out of how many
        which could have woken it.
    """
    held_requests, held_false_wakes = len(requests) // 4, len(false_wakes) // 4
    if not held_requests and not held_false_wakes:
        show("Too few clips to hold any back, so there's nothing to say how the check does.")
        return 0, 0
    show(f"Held back a quarter of the clips {rounds} times - {held_requests} requests and "
         f"{held_false_wakes} false wakes each time:")
    # The same clips held back each run - and the features and the training are the same
    # each run too - so the results only change when the files or the labels do.
    rng = np.random.default_rng(0)
    settings = sorted(set(SETTINGS) | {guard})
    kept = {setting: [0, 0] for setting in settings}
    reached, unheard = [0, 0], [0, 0]
    for _ in range(rounds):
        out_requests = set(rng.permutation(len(requests))[:held_requests])
        out_false_wakes = set(rng.permutation(len(false_wakes))[:held_false_wakes])
        pipeline = fit(*training_set(
            recordings[0] + [found for i, found in enumerate(requests) if i not in out_requests],
            recordings[1] + [found for i, found in enumerate(false_wakes) if i not in out_false_wakes]))
        for clips, held, side in ((requests, out_requests, 0), (false_wakes, out_false_wakes, 1)):
            for i in held:
                best = best_check_score(pipeline, clips[i])
                if best is None:
                    unheard[side] += 1
                    continue
                reached[side] += 1
                for setting in settings:
                    kept[setting][side] += best >= setting
    for setting in settings:
        requests_kept, false_wakes_kept = kept[setting]
        show(f"  at {setting}, kept {_share(requests_kept, reached[0], 'requests')} and stopped "
             f"{_share(reached[1] - false_wakes_kept, reached[1], 'false wakes')}")
    if any(unheard):
        show(f"  {unheard[0]} requests and {unheard[1]} false wakes held back never scored {MIN_SCORE} or more "
             f"again, so they're left out")
    return kept[guard][0], reached[0]


def enough_kept(kept: int, reached: int, force: bool, show: Callable[[str], None], guard: float):
    """
    Refuses a check which kept too few of the held-back requests to be saved, unless forced.

    Args:
        kept: How many held-back requests it kept at the guard's setting.
        reached: Out of how many.
        force: Save it whatever, as --force says.
        show: Shows the user a line.
        guard: That setting.

    Returns:
        Whether it kept enough - False for a check saved only as it's forced.

    Raises:
        ValueError: It kept under KEEP_AT_LEAST of them, or there were none to tell by,
            and it isn't forced.
    """
    if not reached:
        problem = "there were no held-back requests to tell how it does"
    elif kept < KEEP_AT_LEAST * reached:
        problem = (f"kept only {_share(kept, reached, 'held-back requests')} at {guard}, "
                   f"under {round(100 * KEEP_AT_LEAST)}%")
    else:
        return True
    if not force:
        raise ValueError(f"{problem}, so the check wasn't saved, as it could stop you - check the labels, or "
                         f"run it again with --force to save it anyway")
    show(f"{problem[0].upper()}{problem[1:]}, but saving the check anyway, as --force says.")
    return False


def keep_previous(check_path: str) -> Optional[str]:
    """
    Keeps the check there now, if any, as check_path + ".previous", readable by you only -
    so one which turns out worse can be put back by hand - and the one kept as that
    before as check_path + ".previous-2". Two trainings in a row, the first a bad one
    saved with --force, still leave the good check to put back.

    Args:
        check_path: Where the check is saved.

    Returns:
        Where the last one was kept, or None if there wasn't one.

    Raises:
        OSError: It couldn't be read or kept.
    """
    try:
        with open(check_path) as file:
            text = file.read()
    except FileNotFoundError:
        return None
    previous = check_path + ".previous"
    try:
        os.replace(previous, previous + "-2")
    except FileNotFoundError:
        pass
    storage.save_text(previous, text)
    return previous


def keep_last_passed(check_path: str, data: Optional[dict]) -> Optional[str]:
    """
    Keeps the last check saved without --force as check_path + ".passed", which forced ones
    never replace - kept two back alone, three forced in a row would lose it. A check from
    before there was such a file is taken for one, at the first forced save after it.

    Args:
        check_path: Where the check is saved - after keep_previous has kept the one before.
        data: The check just saved, if it was saved without --force; None if forced.

    Returns:
        Where the last check saved without --force is, if it isn't the one just saved.

    Raises:
        OSError: It couldn't be kept.
    """
    passed = check_path + ".passed"
    if data is not None:
        voice_check.save(data, passed)
        return None
    if not os.path.exists(passed) and os.path.exists(check_path + ".previous"):
        with open(check_path + ".previous") as file:
            storage.save_text(passed, file.read())
    return passed if os.path.exists(passed) else None


def _wavs(folder: str) -> List[str]:
    """The WAV files in a folder, in order - none if there's no folder."""
    if not os.path.isdir(folder):
        return []
    return sorted(name for name in os.listdir(folder) if name.endswith(".wav"))


def train(wake_folder: str, labels_path: str, check_path: str, model: str, extract: Callable[[str], Steps],
          rounds: int = ROUNDS, show: Callable[[str], None] = print, fit: Optional[Callable] = None,
          force: bool = False, guard: float = voice_check.DEFAULT_THRESHOLD) -> dict:
    """
    Trains the check on the recordings and the labelled clips, says how it does on
    held-back clips, and saves it - if it kept enough of them - keeping the last one.
    Deletes nothing.

    Args:
        wake_folder: The folder holding hey_nova, not_hey_nova and clips.
        labels_path: The labels file.
        check_path: Where the check is saved.
        model: The wake word model's name, saved with the check.
        extract: Scores a file - steps, for the file at a path.
        rounds: How many times clips are held back.
        show: Shows the user a line.
        fit: openWakeWord's train_verifier_model, unless it's a test.
        force: Save it even if it kept too few held-back requests - see enough_kept.
        guard: The setting it's judged at for that - see guard_setting.

    Returns:
        The check's data, as saved.

    Raises:
        ValueError: A label doesn't make sense, a labelled clip isn't there, there's
            nothing to learn from, or the check kept too few held-back requests.
        OSError: A file couldn't be read, or the check couldn't be saved.
    """
    if fit is None:
        # Imported here, so scikit-learn is only loaded to train.
        from openwakeword.custom_verifier_model import train_verifier_model as fit

    clips_folder = os.path.join(wake_folder, CLIPS_FOLDER)
    if not os.path.exists(labels_path):
        raise ValueError(f"there's no labels file at {labels_path}. It says what each clip in {clips_folder} was, one "
                         f"to a line - the clip's file name, then pos, neg or drop - and is written by hand, once the "
                         f"satellite has kept some clips with wake_clips.keep on: the top of this script says how")
    labels = read_labels(labels_path)
    clips = _wavs(clips_folder)
    missing = sorted(set(labels) - set(clips))
    if missing:
        raise ValueError(f"{', '.join(missing)} {'is' if len(missing) == 1 else 'are'} in {labels_path} "
                         f"but not in {clips_folder}")
    hey_nova = _wavs(os.path.join(wake_folder, HEY_NOVA_FOLDER))
    not_hey_nova = _wavs(os.path.join(wake_folder, NOT_HEY_NOVA_FOLDER))
    pos = [name for name in clips if labels.get(name) == "pos"]
    neg = [name for name in clips if labels.get(name) == "neg"]
    dropped = sum(labels.get(name) == "drop" for name in clips)
    unlisted = sum(name not in labels for name in clips)

    show(f"Scoring {len(hey_nova)} recordings of the wake word, {len(not_hey_nova)} of other sounds and "
         f"{len(pos) + len(neg)} clips...")
    recordings = ([extract(os.path.join(wake_folder, HEY_NOVA_FOLDER, name)) for name in hey_nova],
                  [extract(os.path.join(wake_folder, NOT_HEY_NOVA_FOLDER, name)) for name in not_hey_nova])
    requests = [extract(os.path.join(clips_folder, name)) for name in pos]
    false_wakes = [extract(os.path.join(clips_folder, name)) for name in neg]

    passed = enough_kept(*held_back(recordings, requests, false_wakes, rounds, fit, show, guard), force, show, guard)

    pipeline = fit(*training_set(recordings[0] + requests, recordings[1] + false_wakes))
    counts = {HEY_NOVA_FOLDER: len(hey_nova), NOT_HEY_NOVA_FOLDER: len(not_hey_nova), "pos": len(pos),
              "neg": len(neg)}
    data = voice_check.from_pipeline(pipeline, model, counts)
    previous = keep_previous(check_path)
    voice_check.save(data, check_path)
    last_passed = keep_last_passed(check_path, data if passed else None)
    show(f"Trained on {len(hey_nova)} recordings of the wake word, {len(not_hey_nova)} of other sounds, "
         f"{len(pos)} clips marked pos and {len(neg)} marked neg - {dropped} marked drop and {unlisted} not "
         f"listed were left out.")
    show(f"Saved the check as {check_path}{f', and kept the last one as {previous}' if previous else ''}. "
         f"Restart Nova to use it.")
    if last_passed:
        show(f"The last check saved without --force is kept as {last_passed} - put it back as {check_path} if "
             f"this one stops you.")
    return data


def _rounds(text: str) -> int:
    """For argparse: a whole number above zero."""
    try:
        number = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("must be a whole number") from None
    if number < 1:
        raise argparse.ArgumentTypeError("must be above zero")
    return number


def parse_arguments(argv: Optional[List[str]] = None) -> argparse.Namespace:
    """
    Args:
        argv: The command line's arguments - sys.argv's, unless it's a test.

    Returns:
        labels, rounds and force.
    """
    parser = argparse.ArgumentParser(description="Trains Nova's voice check - see the top of this file.")
    parser.add_argument("labels", nargs="?", default=LABELS_FILE,
                        help=f"the labels file, a clip's file name and pos, neg or drop to a line "
                             f"(default {LABELS_FILE})")
    parser.add_argument("--rounds", type=_rounds, default=ROUNDS,
                        help=f"how many times clips are held back to say how it does (default {ROUNDS})")
    parser.add_argument("--force", action="store_true",
                        help=f"save the check even if it keeps under {round(100 * KEEP_AT_LEAST)}%% of the "
                             "held-back requests at the satellite's setting")
    return parser.parse_args(argv)


def main():
    arguments = parse_arguments()

    # Imported here rather than at the top, so --help and the rest can be used and
    # tested on a machine without the Pi's wake word packages.
    from voice_assistant.config import Config
    from voice_assistant.wake_word import WakeWordDetector

    def show(line: str):
        # Over ssh, Python holds output back until a block's worth has built up, which
        # would leave the user waiting to see how far it's got.
        print(line, flush=True)

    guard, said = guard_setting(STATE_FILE)
    show(said)
    # The same wake word model as Nova, so the features are the ones it scores the check on.
    detector = WakeWordDetector(config=Config())
    try:
        train(WAKE_FOLDER, arguments.labels, voice_check.FILE, detector.wake_word_key,
              lambda path: steps(read_wav(path), detector.model, detector.wake_word_key),
              rounds=arguments.rounds, show=show, force=arguments.force, guard=guard)
    except (OSError, ValueError) as e:
        sys.exit(f"Couldn't train the voice check: {e}")


if __name__ == "__main__":
    main()
