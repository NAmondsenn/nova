"""
Wake Word Module.

Listens on the satellite for the wake word - "Hey Nova", unless config.yaml names
another - with openWakeWord, through the microphone, which is opened once and never
closed (see microphone.py). Once a voice check has been trained, only the user saying
it wakes Nova (see voice_check.py).
"""

import os
import re
import logging
from typing import Callable, Dict, Optional
try:
    from openwakeword.model import Model
    IMPORT_ERROR: Optional[ImportError] = None
except ImportError as error:
    # A push-to-talk satellite, such as the PC, doesn't install openWakeWord. Nothing
    # then makes a detector - see WakeWordDetector. Kept, as on the Pi it may be one of
    # openWakeWord's own libraries which is missing, not openWakeWord itself.
    Model = None
    IMPORT_ERROR = error
from voice_assistant import paths, storage, voice_check
from voice_assistant.microphone import RATE, Microphone
from voice_assistant.wake_phrase import DEFAULT_WAKE_WORD, STOCK_WAKE_WORDS

logger = logging.getLogger(__name__)

# Whether the microphone's muted - from Home Assistant or the settings page - kept in
# the data folder (see paths.py), so it stays muted across a restart.
MICROPHONE_FILE = os.path.join(paths.DATA_DIR, "microphone.json")

# openWakeWord works through audio 80ms at a time - this many samples at 16kHz.
CHUNK_SAMPLES = 1280

# Seconds of the audio just gone which the model works through before listening for
# real. It judges each moment on the second or so before it, so started from nothing
# it couldn't hear "Hey Nova" for about a second - just when someone answering a
# reply is most likely to say it.
CATCH_UP_SECONDS = 2.0

# The one of openWakeWord's own models listened for when the configured wake word has no
# model at all: none copied into models/, and it isn't one of the stock wake words.
# setup.sh downloads every stock model, this one among them.
STAND_IN_MODEL = "hey_jarvis"
STAND_IN_WAKE_WORD = STOCK_WAKE_WORDS[STAND_IN_MODEL]

def _wake_word_filename(phrase):
    """
    Turns a wake word phrase into the model filename convention
    its .onnx model uses.
    """
    return re.sub(r'\s+', '_', phrase.strip().lower())

class WakeWordDetector:
    """
    A simple wake word detector using the openWakeWord library. The wake word phrase,
    whose .onnx model gets loaded, comes from config.yaml rather than being hardcoded: a
    model of the user's own in models/, or one of openWakeWord's stock wake words.
    The sensitivity can be adjusted to make detection more or less strict, with a value
    between 0 and 1. Muted, from Home Assistant or the settings page, it never hears the
    wake word - but alarms and timers still ring, and Home Assistant's messages are
    still said. With a voice check, the wake word counts only in the user's voice -
    except over Nova's own sound.
    """

    def __init__(self, config=None, sensitivity=None, microphone=None,
                 playing: Optional[Callable[[], bool]] = None):
        """
        Args:
            config: Configs loaded from config.yaml.
            sensitivity: Overrides the configured wake_word_confidence.
            microphone: The shared Microphone to listen through. Left out, one is
                opened on first use - for running the detector on its own, as
                scripts/manual/check_wake_word.py does.
            playing: Says whether the satellite is making a sound of its own - an
                alarm, a reply, music - when the voice check would stop a wake. Over
                one, the wake word alone counts. Called on the listening thread, so it
                must answer at once. Left out, nothing is.

        Raises:
            RuntimeError: openWakeWord couldn't be imported, saying why.
        """
        if Model is None:
            raise RuntimeError(f"openwakeword couldn't be imported: {IMPORT_ERROR}") from IMPORT_ERROR
        # Pulls sensitivity from config.yaml's "thresholds" section, the wake word
        # phrase from "assistant", and the mic sample rate from "audio".
        thresholds_config = config.section("thresholds") if config else {}
        assistant_config = config.section("assistant") if config else {}
        audio_config = config.section("audio") if config else {}

        # Mic settings come from the same audio section the rest of the app uses.
        self.mic_rate = audio_config.get("sample_rate", 48000)
        self.microphone = microphone
        self.playing = playing
        # The microphone position at which the wake word was last heard - see listen_once.
        self.heard_at = None

        self.sensitivity = sensitivity if sensitivity is not None else thresholds_config.get("wake_word_confidence",
                                                                                             0.5)
        # The usual sensitivity, which the brain sends beside the one in force: that one is
        # higher while something plays in the room, and a wake it alone dropped is logged -
        # see listen_once. None until the brain says, and from a brain which doesn't.
        self.usual_sensitivity: Optional[float] = None
        self.wake_word_phrase = assistant_config.get("wake_word", DEFAULT_WAKE_WORD)
        self.wake_word_key = _wake_word_filename(self.wake_word_phrase)
        model_path = os.path.join(paths.MODELS_DIR, f"{self.wake_word_key}.onnx")

        # Whether what's listened for is the stand-in, not the wake word that was asked for -
        # said to the brain, for the settings page to say so.
        self.stand_in = False
        # A model of the user's own is trained separately and copied in by hand (see the
        # README), and is what loads whenever it's there. Without one, a stock wake word
        # is openWakeWord's own model, loaded by its bare name, which is also the name it
        # scores under. Only a wake word with neither has "Hey Jarvis" stand in for it - a
        # satellite which didn't start at all would be far worse.
        if not os.path.exists(model_path):
            if self.wake_word_key in STOCK_WAKE_WORDS:
                self.wake_word_phrase = STOCK_WAKE_WORDS[self.wake_word_key]
                model_path = self.wake_word_key
            else:
                stock = list(STOCK_WAKE_WORDS.values())
                logger.warning(f"No wake word model for '{self.wake_word_phrase}': there's none at {model_path}, "
                               f"and it isn't one of openWakeWord's own, so listening for "
                               f"'{STAND_IN_WAKE_WORD}' until its model's copied in. Or choose {', '.join(stock[:-1])} "
                               f"or {stock[-1]} as the wake word, which need no model of their own (see \"The wake "
                               f"word model\" in the README)")
                self.stand_in = True
                self.wake_word_phrase = STAND_IN_WAKE_WORD
                self.wake_word_key = model_path = STAND_IN_MODEL

        logger.info(f"Loading openWakeWord model for '{self.wake_word_phrase}'...")
        # inference_framework is set to "onnx" rather than the default "tflite".
        # This is because tflite-runtime has no wheels for Python 3.12+ and the wake word
        # models are .onnx files anyway.
        self.model = Model(wakeword_models=[model_path], inference_framework="onnx")
        logger.info(f"openWakeWord initialised with '{self.wake_word_key}' model")

        self.voice_check = self._load_voice_check()
        # How sure the check must be that it's the user's voice, until the brain says -
        # 0 for no check. Set from the brain's thread as sensitivity is, which is safe as
        # listen_once only reads it.
        self.voice_check_threshold = voice_check.DEFAULT_THRESHOLD

        self._muted = self._load_muted()
        if self._muted:
            logger.info(f"The microphone's muted, so '{self.wake_word_phrase}' won't be heard until it's unmuted")

    def _load_voice_check(self) -> Optional[voice_check.VoiceCheck]:
        """
        The trained check of the user's voice, if there's one for this wake word's model.

        Returns:
            The check, or None for none, so any voice saying the wake word wakes Nova.
        """
        # Never allowed to stop the satellite starting, which would shut the user out
        # altogether - load itself never raises, and this guards what it's given.
        try:
            frames = self.model.model_inputs[self.wake_word_key]
        except Exception as e:
            logger.warning(f"Couldn't tell how many frames the '{self.wake_word_key}' model judges, so any "
                           f"voice saying the wake word wakes Nova: {e}")
            return None
        check = voice_check.load(voice_check.FILE, model=self.wake_word_key, frames=frames)
        if check is not None:
            logger.info(f"Waking only for your voice saying '{self.wake_word_phrase}', with the voice check "
                        f"in {voice_check.FILE}")
        return check

    def _voice_score(self, threshold: float) -> Optional[float]:
        """
        How sure the voice check is that the moment just heard is the user's voice.

        Args:
            threshold: How sure it must be - 0 for no check.

        Returns:
            The check's score, or None if it isn't asked - there's no check, it's set
            to 0, or it went wrong - and the wake counts.
        """
        if self.voice_check is None or threshold <= 0:
            return None
        try:
            features = self.model.preprocessor.get_features(self.model.model_inputs[self.wake_word_key])
            return float(self.voice_check.score(features))
        except Exception as e:
            # The user shut out by a fault is worse than a film waking Nova.
            logger.warning(f"Couldn't check it's your voice, so the wake word counts: {e!r}")
            return None

    def _over_own_sound(self) -> bool:
        """
        Whether the satellite is making a sound of its own, so the user's voice comes
        mixed with it - an alarm at full volume, most of all. The check was never
        trained on that, and the wake word is how the user stops it: with the brain
        away, the only way. A film can't make Nova ring, so a false wake then only stops
        something already sounding.

        Returns:
            True if it is - or if it can't be told, as the user shut out by a fault is
            worse than a film waking Nova.
        """
        if self.playing is None:
            return False
        try:
            return bool(self.playing())
        except Exception as e:
            logger.warning(f"Couldn't tell whether Nova's making a sound, so the wake word counts: {e!r}")
            return True

    def _note_under(self, under: Optional[Dict], score: float) -> Optional[Dict]:
        """
        Follows a wake word which would have woken Nova at its usual sensitivity but not at
        the one in force, raised while something plays in the room, and logs it once it has
        passed - with both, and the voice check's score, as a wake the check refuses is. It
        left no trace at all, so what the raised sensitivity cost couldn't be counted.

        One "Hey Nova" scores over several moments, climbing and then falling away: logged
        at the first, every wake would be logged as dropped on its way up, and its tail
        again on its way down. So a run is every moment in a row at the usual sensitivity
        or more, logged as it ends, by its highest score, and only if none of it reached
        the sensitivity in force - one which did is a wake, or the voice check's to refuse
        and log. Nothing is played, sent or kept, and the voice is scored once, at the run's
        first moment, which is the one the check would have judged at the usual sensitivity.

        Args:
            under: The run under way, as this returned it for the moment before - None for none.
            score: This moment's score.

        Returns:
            The run under way now, or None.
        """
        usual = self.usual_sensitivity
        if usual is None or self._muted:
            return None
        if score >= usual:
            reached = score >= self.sensitivity
            if under is None:
                # Not scored for one which starts as a wake: that is the wake's own to do.
                under = {"score": score, "needed": self.sensitivity, "usual": usual, "reached": reached,
                         "voice": None if reached else self._voice_score(self.voice_check_threshold)}
            under["score"] = max(under["score"], score)
            under["reached"] = under["reached"] or reached
            return under
        if under is not None and not under["reached"]:
            voice = "" if under["voice"] is None else f" (voice: {under['voice']:.2f})"
            logger.info(f"Heard '{self.wake_word_phrase}' ({under['score']:.2f}) but something's playing in the room, "
                        f"where it needs {under['needed']:g} rather than the usual {under['usual']:g}, so not "
                        f"waking{voice}")
        return None

    @property
    def muted(self) -> bool:
        """Whether the microphone's muted, so the wake word goes unheard."""
        return self._muted

    def set_muted(self, muted: bool):
        """
        Mutes or unmutes the microphone, straight away - even part way through
        listen_once - and for every restart after.

        Args:
            muted: True to stop the wake word being heard.
        """
        self._muted = bool(muted)
        try:
            storage.save_json(MICROPHONE_FILE, {"muted": self._muted})
        except OSError as e:
            # It's still muted or unmuted until Nova restarts, just not after.
            logger.error(f"Couldn't save whether the microphone's muted: {e}")

    @staticmethod
    def _load_muted() -> bool:
        """Whether the last run left the microphone muted - not, if that can't be told."""
        try:
            saved = storage.load_json(MICROPHONE_FILE, default={})
        except (OSError, ValueError) as e:
            logger.error(f"Couldn't read whether the microphone's muted, so it isn't: {e}")
            return False
        return isinstance(saved, dict) and saved.get("muted") is True

    def listen_once(self, until=None):
        """
        Listens for the wake word, reading the shared microphone stream 80ms at a
        time from the moment this is called. Loops until the wake word is heard - in
        the user's voice, with a voice check.

        Args:
            until: Called between each 80ms - listening stops once it returns True.
                For hearing the wake word over a reply, until the reply has
                finished. Called while the next 80ms is waited for, too - as each
                block of it arrives, about twice in every 80ms, and every quarter of a
                second while the microphone gives nothing - so one which has died
                doesn't keep the satellite from being stopped or restarted, and so it
                must cost next to nothing. None listens until the wake word is heard.

        Returns:
            The confidence score as a float, or None if `until` stopped it first.
            heard_at is set to the microphone position the wake word was heard
            at, so a recording can carry on from there.
        """
        if self.microphone is None:
            self.microphone = Microphone(sample_rate=self.mic_rate)

        if until is None:
            logger.info(f"Listening for '{self.wake_word_phrase}'...")
        self.model.reset()

        # The model catches up on the last couple of seconds first - but never from
        # before the last wake word, which would only be heard again - and only what
        # comes after now can wake it.
        now = self.microphone.position
        reader = self.microphone.listen(start=max(0, now - int(CATCH_UP_SECONDS * RATE), self.heard_at or 0))
        # Whether the check has stopped a moment of this run of moments scoring sensitivity
        # or more. One "Hey Nova" scores over several 80ms moments, so a stopped one is
        # logged once rather than 2 to 5 times, which made counting them fiddly.
        stopped = False
        # A run of moments scoring the usual sensitivity or more, which is logged if none of
        # it reaches the one in force, raised while something plays in the room - see _note_under.
        under: Optional[Dict] = None
        while True:
            if until is not None and until():
                return None
            heard = reader.read(CHUNK_SAMPLES, until=until)
            if heard is None:
                # Stopped while waiting on a microphone which is giving nothing.
                return None
            # Feeds audio into the openWakeWord model and gets the prediction score for the configured wake word
            prediction = self.model.predict(heard)
            if reader.position <= now:
                continue
            score = prediction.get(self.wake_word_key, 0)
            if score < self.sensitivity:
                stopped = False
            under = self._note_under(under, score)

            # Returns the confidence score and logs it if the wake word is detected.
            # Muted, the wake word is ignored here, rather than the audio going
            # unread, so the model keeps up with the microphone and hears it again
            # the moment it's unmuted. The same goes for the wake word said over a
            # reply - see satellite.py.
            if score >= self.sensitivity and not self._muted:
                # Read once, as the brain may change it part way through.
                threshold = self.voice_check_threshold
                voice = self._voice_score(threshold)
                refused = voice is not None and voice < threshold
                # Only asked once the check would stop it, so an ordinary moment never waits on it.
                over_own_sound = refused and self._over_own_sound()
                if refused and not over_own_sound:
                    # Not a wake at all, so nothing's played, sent or kept as a clip, and
                    # the next moment - often the same "Hey Nova", still scoring - is
                    # judged afresh.
                    if not stopped:
                        logger.info(f"Heard '{self.wake_word_phrase}' ({score:.2f}) but not in your voice "
                                    f"({voice:.2f}), so not waking")
                    stopped = True
                    continue
                self.heard_at = reader.position
                if voice is None:
                    logger.info(f"Wake word detected! (confidence: {score:.2f})")
                elif over_own_sound:
                    # With the voice score all the same, to see how the check does over Nova's sound.
                    logger.info(f"Wake word detected! (confidence: {score:.2f}, voice: {voice:.2f} - not checked, "
                                f"over Nova's own sound)")
                else:
                    logger.info(f"Wake word detected! (confidence: {score:.2f}, voice: {voice:.2f})")
                return float(score)
