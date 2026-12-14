"""
Wake Phrase Module.

The wake word as words - what it is when config.yaml doesn't say, and taking it off
the front of what speech-to-text heard.

Kept apart from wake_word.py, which listens for it, so the brain can use it without
the satellite's audio libraries: it has no microphone, so no PortAudio for
sounddevice to load.
"""

import re

# Fallback wake word phrase if no config is passed in
DEFAULT_WAKE_WORD = "Hey Nova"

# openWakeWord's own wake words, which every satellite has once set-up has run: the name each
# model is loaded by, and the words it hears. A satellite may be set to any of them with no
# model of the user's own. The package's "timer" and "weather" models aren't wake words.
STOCK_WAKE_WORDS = {"hey_jarvis": "Hey Jarvis", "alexa": "Alexa", "hey_mycroft": "Hey Mycroft",
                    "hey_rhasspy": "Hey Rhasspy"}

# How the wake word's last word has been heard on its own, as a recording of only the wake word: Nemotron's
# "Novo", Parakeet's "Noble" (30 Nov) and "over" (24 Nov), as "Over." is already taken off. Real words only
# count as it alone, so "Noble Rot" and "over the weekend" are kept.
MISHEARD = {"nova": ("novo", "noble", "over")}
# What may be heard with the wake word in a recording of nothing else.
FILLER = {"uh", "um", "er", "erm", "ah", "oh", "hmm", "mm"}


def strip_wake_word(text, phrase=DEFAULT_WAKE_WORD, misheard=True):
    """
    Removes the wake word from the start of a transcription.

    A recording starts a moment before the wake word was detected (see
    recording.record_until_silence), so its end is sometimes transcribed too -
    "Nova. Stop." - which would stop a short reply like that being recognised as
    dismissing a timer, since every word of one has to be a dismissal.

    Args:
        text: What speech-to-text heard.
        phrase: The wake word, e.g. "Hey Nova".
        misheard: Whether the end of the wake word, misheard, may be in front as well - only in a
            recording the wake word began. False for one it didn't - a turn of an open conversation,
            the answer to a question, a press - where only the whole of it, said anyway, is taken
            off: "Goodbye, Nova." and "Start over." there are the user's own words.

    Returns:
        The text without the wake word in front, e.g. "Stop."
    """
    words = phrase.split()
    if not words:
        return text

    # Matches the whole phrase or only the end of it ("Hey Nova" or just "Nova"),
    # along with whatever punctuation speech-to-text put around it - but only as whole
    # words, so "Novak Djokovic" is left as it is.
    pattern = ""
    for word in words[:-1]:
        pattern = rf"(?:{pattern}{re.escape(word)}\W+)?"
    pattern = rf"^\W*{pattern}{re.escape(words[-1])}\b\W*"

    rest = re.sub(pattern, "", text, count=1, flags=re.IGNORECASE)

    # Speech-to-text often mishears the end of the wake word, too, and puts it in front of
    # the request as a little clause of its own - "In Nova, what's the weather?",
    # "Turn over, set a one minute timer". Up to two words ending in the wake word,
    # or in what "Nova" most often turns into, are taken off as well - but only with
    # punctuation straight after, so "Over the weekend, remind me..." is left alone.
    if misheard and rest == text:
        endings = [re.escape(words[-1])] + (["over"] if words[-1].lower() == "nova" else [])
        misheard = rf"^\W*(?:\w+\W+)?(?:{'|'.join(endings)})[.,!?]+\s*"
        rest = re.sub(misheard, "", text, count=1, flags=re.IGNORECASE)

    return rest[:1].upper() + rest[1:]


def only_wake_word(text, phrase=DEFAULT_WAKE_WORD, misheard=True):
    """
    Whether all that speech-to-text heard is the wake word - "Nova.", "Hey, Nova.", "Novo.",
    "Um, Nova." - so the recording held nothing else.

    Args:
        text: What speech-to-text heard.
        phrase: The wake word, e.g. "Hey Nova".
        misheard: Whether it may be the wake word misheard, as for strip_wake_word - False for a
            recording no wake word began, where "Over." and "Noble." are words the user said.

    Returns:
        True if there are words and they are only the wake word's, its last word as it's
        been misheard (see MISHEARD) or filler, with the last word or a mishearing of it
        among them - or the whole of it is taken off by strip_wake_word.
    """
    words = re.findall(r"[a-z0-9']+", text.lower())
    wake = phrase.lower().split()
    if not words or not wake:
        return False
    if not strip_wake_word(text, phrase, misheard).strip():
        return True
    ending = {wake[-1], *(MISHEARD.get(wake[-1], ()) if misheard else ())}
    return (any(word in ending for word in words)
            and all(word in ending or word in wake or word in FILLER for word in words))
