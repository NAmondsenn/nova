"""
Text-to-Speech Module
Handles converting text responses to speech using Piper.

Piper used to be started afresh for every reply, loading its voice each time, and
the whole reply was written to a WAV file on the SD card before any of it could
play. Measured on the Pi, loading the voice alone took 0.35s of every reply. Now a
Piper process is started ahead of time, so its voice is already loaded when there's
something to say, and its audio is handed over as each sentence is ready, straight
from memory.
"""

import json
import logging
import os
import re
import select
import subprocess
import threading
import time
import wave
from collections import OrderedDict
from typing import Callable, Iterator, Optional

import numpy as np

from voice_assistant import paths
from voice_assistant.clock import spoken_clock_time
from voice_assistant.google_calendar import _ordinal
from voice_assistant.logging_setup import TRANSCRIPT
from voice_assistant.phone_numbers import said_aloud

# Logger setup
logger = logging.getLogger(__name__)

# Seconds to wait for Piper's next sentence before giving up on it. A long sentence
# takes about a second on the Pi, so this only ever runs out if Piper has hung.
SENTENCE_TIMEOUT = 10.0

# How many recent things said are kept, already synthesised. A timer says the same
# "Your 10 minute timer is done" every round until it's dismissed.
RECENT_PHRASES = 8

# A hyphen or any of Unicode's hyphens and dashes from U+2010 to U+2015, as Claude may write
# any - the same as football_words' _DIGIT_DASH, less the minus sign, which between two
# numbers is a sum.
DASH = r"[-‐-―]"

# What each currency's one and many are called, and its hundredths.
_CURRENCIES = {"£": ("pound", "pounds", "penny", "pence"), "$": ("dollar", "dollars", "cent", "cents"),
               "€": ("euro", "euros", "cent", "cents")}
_SCALES = {"k": "thousand", "m": "million", "b": "billion", "bn": "billion", "tn": "trillion"}
# A scale of one letter has to touch its number, or the M of "a £5 M&S voucher" would be a million.
_AMOUNT = (r"(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?"
           r"(?:(?:[\s-](?=bn|tn|thousand|\w+illion))?(k|m|bn?|tn|thousand|million|billion|trillion)\b)?")
# An amount or a range of two. With spaces round its dash the second needs its sign as well, or "£60 - 5-a-side"
# would be a range.
_MONEY = re.compile(rf"(\ban?\s+)?(?<![a-z$])([£$€])\s?{_AMOUNT}"
                    rf"(?:(?:{DASH}[£$€]?|\s+{DASH}\s+[£$€]){_AMOUNT})?(?=([a-z]?))", re.IGNORECASE)

_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
           "November", "December")
# "2", "2nd" or "2nd of", but not "2 of", as "they won 3 of December's 5 games" isn't a date.
_DAY = r"(0?[1-9]|[12]\d|3[01])(?:(?:st|nd|rd|th)(?:\s+of)?)?"
# A day of a month, or two of them, with a word before it which "the" can't follow. Not the end of a longer number, a
# time, a score or a price.
_DATE = re.compile(rf"(\b(?:the|an?|my|your|our|their|every|each|this)\s+)?(?<![\w.:,/£$€-])(?<!{DASH}){_DAY}"
                   rf"(?:(\s*{DASH}\s*|\s+to\s+|\s+and\s+|\s+or\s+){_DAY})?"
                   rf"\s+((?-i:{'|'.join(_MONTHS)}|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec))\b", re.IGNORECASE)


def _said_money(match: "re.Match") -> str:
    """An amount of _MONEY as it's said: "60 pounds", "6 pounds 93", "85 pence", "10 to 15 pounds", "a 60 pound"."""
    article, sign, whole, part, scale, whole_to, part_to, scale_to, after = match.groups()
    # "a £60 deposit" is "a 60 pound deposit".
    one, many, penny, pence = _CURRENCIES[sign]
    many = one if article else many
    if part:
        # "£1.5-2 million" is millions both times.
        scale = scale or scale_to

    def said(whole: str, part: Optional[str], scale: Optional[str], named: bool = True) -> str:
        if scale or len(part or "") > 2:
            number = whole + (f".{part}" if part else "")
            number += f" {_SCALES.get(scale.lower(), scale.lower())}" if scale else ""
            return f"{number} {many}" if named else number
        hundredths = int((part or "0").ljust(2, "0"))
        name = one if whole == "1" else many
        if not hundredths:
            return f"{whole} {name}" if named else whole
        few = f"{hundredths} {penny if hundredths == 1 else pence}"
        if int(whole.replace(",", "")) == 0:
            return few
        return f"{whole} {name} and {few}" if hundredths < 10 else f"{whole} {name} {hundredths}"

    words = said(whole, part, scale, named=whole_to is None or bool(part and not scale))
    if whole_to is not None:
        words += f" to {said(whole_to, part_to, scale_to)}"
    # "£60pp" is two words.
    return (article or "") + words + (" " if after else "")


def _said_date(match: "re.Match") -> str:
    """A date of _DATE as it's said: "the 2nd of January", "the 2nd to the 5th of January"."""
    before, day, joined, day_to, month = match.groups()
    words = f"{before or 'the '}{_ordinal(int(day))}"
    if day_to and int(day) < int(day_to):
        joined = joined.strip().lower()
        words += f" {joined if joined in ('and', 'or') else 'to'} the {_ordinal(int(day_to))}"
    elif day_to:
        # Not two days of a month, such as "3-2 January", which is a score.
        return match.group()
    return f"{words} of {next(name for name in _MONTHS if name.startswith(month[:3]))}"


def speakable(text: str) -> str:
    """
    Rewrites what Piper reads wrongly. Its text reader takes a time on the hour
    digit by digit - "2:00 PM" came out as "two zero zero P M", "7:05" as "seven
    zero five" - whether the time came from the clock or from Claude. "3:30 PM" it
    reads properly, so that's left alone. Claude's "12 AM" and "12 PM" become
    "midnight" and "noon", as Nova's own times are (see clock.spoken_clock_time).
    And a dash between numbers it reads as "dash" - Claude's "England won 3-2"
    came out as "three dash two", though it's told not to write one. Money it reads sign
    first, "£60" as "pound sixty", and "2 January" as "two January", both of which the
    helper's answers are full of - as they are of a website's "18:00", said as "6 PM",
    which Nova's own times are too. "10:30" may be either half of the day, so is left.
    And a phone number it reads in one breath.

    Args:
        text: What's to be said.

    Returns:
        e.g. "from 2 PM until 10 PM", "7 oh 5 AM", "the 6 o'clock one", "until midnight",
        "England won 3 to 2", "4 2 3 1", "6 pounds 93", "Saturday the 2nd of January".
    """
    # Before all else, as a phone number may have dashes in it.
    text = said_aloud(text)
    # Before the dashes between numbers, as either may be a range with one.
    text = _DATE.sub(_said_date, _MONEY.sub(_said_money, text))
    # A run of three or more, written close up, is a formation; two numbers are a score or
    # a range. Only the second allows spaces ("1 - 1"), or a dash in a sentence after a
    # score ("won 2-0 - 3 points clear") would join three numbers.
    text = re.sub(rf"\b\d+(?:{DASH}\d+){{2,}}\b", lambda match: " ".join(re.split(DASH, match.group())), text)
    text = re.sub(rf"\b(\d+)\s*{DASH}\s*(\d+)\b", r"\1 to \2", text)
    # Only what can be nothing but the 24-hour clock: from 13:00 on, or with a 0 in front.
    text = re.sub(r"(?<![\d:.])(0\d|1[3-9]|2[0-3]):([0-5]\d)(?!:?\d|\s*[AaPp]\.?\s?[Mm]\b)",
                  lambda match: spoken_clock_time(int(match.group(1)), int(match.group(2))), text)
    # The full stop of "a.m." goes too, unless it also ends the sentence. A 12 after a colon
    # or a dot is the minutes of "3:12 PM", so is left as it is.
    text = re.sub(r"(?<![:.])\b12(?::00)?\s*([AaPp])\.?\s?[Mm]\b(?:\.(?=\s+[a-z]))?",
                  lambda match: "midnight" if match.group(1) in "Aa" else "noon", text)
    text = re.sub(r"\b(\d{1,2}):00(?=\s*[AaPp]\.?\s?[Mm]\b)", r"\1", text)
    text = re.sub(r"\b(\d{1,2}):00\b", r"\1 o'clock", text)
    return re.sub(r"\b(\d{1,2}):0(\d)\b", r"\1 oh \2", text)


class TextToSpeech:
    """Synthesises and outputs speech from text given to Piper TTS."""

    def __init__(self, config):
        """
        Initialise the TTS engine.

        Args:
            config: Configs loaded from config.yaml.
        """

        # Stores the config and resolves the paths to Piper TTS and the voice model.
        self.config = config
        self.piper_path = os.path.join(paths.MODELS_DIR, "piper", "piper")
        self.model_path = os.path.join(paths.MODELS_DIR, "en_US-hfc_female-medium.onnx")

        # Reads the assistant's name from the "assistant" section in config.yaml.
        assistant_config = self.config.section("assistant")
        self.name = assistant_config.get("name", "Nova")

        # Verify Piper is installed, raising error if not - see backend.main for what's said.
        if not os.path.exists(self.piper_path):
            raise paths.NotInstalled(f"Piper, which Nova speaks with, isn't at {self.piper_path}.")

        # Same check but for the voice model.
        if not os.path.exists(self.model_path):
            raise paths.NotInstalled(f"The voice Nova speaks in isn't at {self.model_path}.")

        # The voice's own rate, from the settings file which comes with it.
        self.sample_rate = self._voice_rate(self.model_path + ".json")
        # How fast it speaks, where 1.25 is a quarter faster than the voice's own pace.
        # Changed on the settings page with set_speed, which is why it's kept here.
        self.speed = float(self.config.section("voice").get("speed", 1.0))

        self._lock = threading.Lock()
        # A Piper process with its voice loaded, waiting for something to say.
        self._waiting: Optional[subprocess.Popen] = None
        self._recent: "OrderedDict[str, np.ndarray]" = OrderedDict()
        # Set by close, after which nothing is left waiting - a save racing shutdown
        # would otherwise start a Piper nobody stops. See _prepare_next.
        self._closed = False

        logger.info(f"Piper TTS initialised with model: {self.model_path}")

        # Test Piper on startup using _warmup().
        self._warmup()

    @staticmethod
    def _voice_rate(settings_file: str) -> int:
        """
        The sample rate a Piper voice speaks at.

        Args:
            settings_file: The voice's .onnx.json file.

        Returns:
            Its rate - or 22050, which every medium-quality voice uses, if the file
            can't be read.
        """
        try:
            with open(settings_file, encoding="utf-8") as file:
                return int(json.load(file)["audio"]["sample_rate"])
        except (OSError, ValueError, KeyError, TypeError) as e:
            logger.warning(f"Couldn't read the voice's sample rate, assuming 22050Hz: {e}")
            return 22050

    def _warmup(self):
        """
        Says something to nobody at startup, so a broken Piper shows up in the log
        straight away rather than at the first reply - and leaves the next process
        loaded and waiting.
        """
        logger.info("Warming up Piper TTS...")
        if list(self.stream("Ready.", remember=False)):
            logger.info("Piper warmup complete")
        else:
            logger.warning("Warmup failed: Piper said nothing")

    def _start_piper(self, speed: Optional[float] = None) -> subprocess.Popen:
        """
        Starts a Piper process, which loads its voice and then waits for text.

        Args:
            speed: How fast it speaks, or None for self.speed.

        Returns:
            The process.
        """
        speed = self.speed if speed is None else speed
        # Piper's flag is how long each sound lasts, so 1.25 times as fast is 0.8.
        return subprocess.Popen(
            [self.piper_path, "--model", self.model_path, "--output_raw", "--quiet",
             "--length_scale", str(round(1 / speed, 4))],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def _take_piper(self, speed: float) -> subprocess.Popen:
        """
        A Piper process ready for some text at Nova's own speed: the one already
        loaded and waiting if there is one at that speed, or a fresh one if two things
        are being said at once, or the speed changed since it was read.

        Args:
            speed: How fast it's to speak.

        Returns:
            The process.
        """
        process = None
        with self._lock:
            # The one waiting is always at self.speed - see set_speed.
            if speed == self.speed:
                process, self._waiting = self._waiting, None
        if process is None or process.poll() is not None:
            self._stop(process)
            process = self._start_piper(speed)
        return process

    def _prepare_next(self):
        """
        Starts the next Piper loading its voice, ready for the next thing to say.
        Only once the last has finished, since loading while it was still speaking
        would slow it down.
        """
        with self._lock:
            if self._closed or (self._waiting is not None and self._waiting.poll() is None):
                return
            # One which died waiting - its pipes closed now, not whenever it's collected.
            self._stop(self._waiting)
            try:
                self._waiting = self._start_piper()
            except OSError as e:
                logger.error(f"Couldn't start Piper: {e}")
                self._waiting = None

    def stream(self, text: str, on_start: Optional[Callable[[], None]] = None,
               remember: bool = True, speed: Optional[float] = None) -> Iterator[np.ndarray]:
        """
        Synthesises text, a sentence at a time, as Piper works through it.

        Args:
            text: What to say.
            on_start: Called once the first of the audio is ready, e.g. to time it.
            remember: Keep it in case the same is said again soon - see RECENT_PHRASES.
            speed: How fast to say it, or None for self.speed. Any speed given - the
                settings page's "Hear it", at a speed not yet saved - has a Piper of
                its own, and nothing it says is kept, even at Nova's own speed: it
                mustn't take the Piper waiting for a reply, nor push a timer's phrase
                out of the ones kept.

        Yields:
            The audio, as float32 samples at self.sample_rate. Nothing if synthesis
            failed, which is logged.
        """
        # Quotation marks and new lines are taken out - a new line would be taken
        # as the start of something else to say.
        text = speakable(text.replace('"', "'").replace("\n", " ").strip())
        if not text:
            logger.warning("No text provided.")
            return

        # Read once, so what's said is all at the one speed even if it's changed meanwhile.
        made_at = self.speed if speed is None else speed
        with self._lock:
            one_off = speed is not None or made_at != self.speed
            recent = None if one_off else self._recent.get(text)
            if recent is not None:
                self._recent.move_to_end(text)
        if recent is not None:
            # Said, or a reply in the very words of one before leaves no trace in the log.
            logger.info(f"Saying again: '{text[:50]}...'", extra=TRANSCRIPT)
            if on_start:
                on_start()
            yield recent
            return

        logger.info(f"Synthesising: '{text[:50]}...'", extra=TRANSCRIPT)
        process = None
        pieces = []
        try:
            process = self._start_piper(made_at) if one_off else self._take_piper(made_at)
            # Passed on stdin rather than as an argument or through a shell, so
            # nothing in a reply can ever be run as a command.
            process.stdin.write(text.encode("utf-8") + b"\n")
            process.stdin.close()

            leftover = b""
            while True:
                ready, _, _ = select.select([process.stdout], [], [], SENTENCE_TIMEOUT)
                if not ready:
                    logger.error("Piper stopped responding part way through")
                    return
                data = os.read(process.stdout.fileno(), 65536)
                if not data:
                    break
                # Samples are two bytes each, and a read can end between the two.
                data = leftover + data
                whole = len(data) - len(data) % 2
                leftover = data[whole:]
                if not whole:
                    continue
                piece = np.frombuffer(data[:whole], dtype="<i2").astype(np.float32) / 32768
                if on_start and not pieces:
                    on_start()
                pieces.append(piece)
                yield piece

            if process.wait(timeout=2) != 0:
                logger.error(f"Piper failed: {process.stderr.read().decode(errors='replace').strip()}")
                return
            audio = np.concatenate(pieces) if pieces else np.zeros(0, dtype=np.float32)
            logger.info(f"Generated {len(audio) / self.sample_rate:.2f}s of audio")
            if remember and not one_off and len(audio):
                self._remember(text, audio, made_at)
        except Exception as e:
            logger.error(f"TTS error: {e}")
        finally:
            # Also reached when whoever was reading stops early - the reply was
            # silenced part way - so Piper isn't left working on it.
            if process is not None:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                for pipe in (process.stdin, process.stdout, process.stderr):
                    pipe.close()
            self._prepare_next()

    def _remember(self, text: str, audio: np.ndarray, speed: float):
        """
        Keeps something just said, dropping the least recently said once full.

        Args:
            text: What was said.
            audio: It, as stream yielded it.
            speed: The speed it was said at. Kept only if that's still self.speed, so a
                reply under way as the speed changed isn't said again at the old one.
        """
        with self._lock:
            if speed != self.speed:
                return
            self._recent[text] = audio
            self._recent.move_to_end(text)
            while len(self._recent) > RECENT_PHRASES:
                self._recent.popitem(last=False)

    def set_speed(self, speed: float):
        """
        Changes how fast Nova speaks, from the next thing said - with the next Piper
        started at once, so it's loaded by the time there's something to say.

        Args:
            speed: How fast, e.g. 1.25 for a quarter faster than the voice's own pace.
        """
        # All together under the lock, so nothing is kept or left waiting at the old
        # speed - see _take_piper and _remember.
        with self._lock:
            self.speed = speed
            self._recent.clear()
            process, self._waiting = self._waiting, None
        # With the lock let go, as _prepare_next takes it too.
        self._stop(process)
        self._prepare_next()

    @staticmethod
    def _stop(process: Optional[subprocess.Popen]):
        """Stops a Piper process, if there is one and it's still going, and closes its pipes."""
        if process is None:
            return
        if process.poll() is None:
            process.kill()
            process.wait()
        for pipe in (process.stdin, process.stdout, process.stderr):
            pipe.close()

    def synthesise(self, text, output_file):
        """
        Convert text to speech using Piper and save it as a WAV file. The assistant
        itself streams instead (see stream) - this is for trying the voice out.

        Args:
            text: Text to synthesise.
            output_file: Path to write the WAV file to.

        Returns:
            The output file path on success, or None if synthesis failed.
        """
        pieces = list(self.stream(text))
        if not pieces:
            return None
        audio = np.concatenate(pieces)
        with wave.open(output_file, "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(self.sample_rate)
            file.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
        return output_file

    def close(self):
        """Stops the Piper process waiting for something to say, and has none started again."""
        with self._lock:
            self._closed = True
            process, self._waiting = self._waiting, None
        self._stop(process)


def main():
    """
    Manual testing, run from the project folder as "python -m voice_assistant.text_to_speech".
    This synthesises a list of sample phrases with Piper.
    The audio is not played upon test completion but is saved to a file which can be opened manually.
    """
    from voice_assistant.config import Config

    # Loads config.yaml
    config = Config()

    # Setup logging
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )

    # Initialise TTS
    tts = TextToSpeech(config)

    # Test phrases to be synthesised.
    test_phrases = [
        f"Hello, I am {tts.name}, your personal voice assistant.",
        "The weather today is partly cloudy with a high of twenty two degrees.",
        "I'm turning on the living room lights now.",
        "That would be four.",
        "What's good G"
    ]

    print("\n=== Testing Piper TTS ===\n")

    # Runs synthesis for each phrase and reports success / failure per phrase.
    for i, phrase in enumerate(test_phrases, 1):
        print(f"[{i}/{len(test_phrases)}] Synthesising: '{phrase}'")
        output_file = f"test_tts_{i}.wav"

        started = time.monotonic()
        result = tts.synthesise(phrase, output_file)

        if result:
            print(f"Saved to: {output_file} ({time.monotonic() - started:.2f}s)")
            # Terminal command to play the test file.
            print(f"Play with: aplay {output_file}")
        else:
            print("Failed.")
        print()
    tts.close()

# Tests the TextToSpeech class manually.
if __name__ == "__main__":
    main()
