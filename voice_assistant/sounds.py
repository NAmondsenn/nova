"""
Sounds.

Which file plays for each of the five sounds there is a choice of: the alarm, the timer, the
one before an announcement, the chime for done and the volume beep. The rest of Nova goes by a
sound's own name, "alarm_sound.wav", and the choice on the settings page is looked up only as
it is played, or as a satellite is sent what it rings by itself - so a save is used at once.

The first choice of each is the file of the sound's own name, and the others are beside it with
a letter: alarm_sound.b.wav. All of them are made by scripts/make_sounds.py.
"""

from typing import Dict, NamedTuple, Optional, Tuple


class Choice(NamedTuple):
    """A sound there is a choice of."""
    setting: str                # Its name in config.yaml's `sounds`.
    volume: str                 # The volume it plays at, as volume.py names them.
    options: Tuple[str, ...]    # What it can be, as config.yaml has them, in the order of their letters.


CHOICES: Dict[str, Choice] = {
    "alarm_sound.wav": Choice("alarm_sound", "alarm", ("wooden tune", "calm bell", "digital clock")),
    "timer_beep.wav": Choice("timer_sound", "alarm", ("kitchen timer", "microwave tune", "electronic bell")),
    "announcement_sound.wav": Choice("announcement_sound", "alarm", ("climbing bells", "soft swell", "echoing bell")),
    "success_chime.wav": Choice("chime_sound", "general", ("soft bell", "two quick notes", "drop of water")),
    "volume_beep.wav": Choice("volume_sound", "general", ("plain beep", "two pips", "wooden note")),
}


def file_of(name: str, option: Optional[str]) -> str:
    """
    The file of one choice of a sound.

    Args:
        name: The sound's own name, e.g. "alarm_sound.wav".
        option: Which of its choices, e.g. "calm bell".

    Returns:
        The file's name - the sound's own for its first choice, for anything which isn't a
        choice of it, and for a sound there is no choice of.
    """
    choice = CHOICES.get(name)
    if choice is None or option not in choice.options[1:]:
        return name
    letter = "abcdefgh"[choice.options.index(option)]
    return f"{name[:-len('.wav')]}.{letter}.wav"


def chosen(name: str, config) -> str:
    """The file a sound plays from, as the settings have it now - see file_of."""
    choice = CHOICES.get(name)
    return name if choice is None else file_of(name, config.section("sounds").get(choice.setting))


def volume_of(name: str, volume: float, config) -> float:
    """
    How loud a sound plays - as Nova's volume says, but for the chime for done, which
    `sounds.chime_loudness` makes a percentage of that, and never more than full.

    Args:
        name: The sound's own name, e.g. "success_chime.wav".
        volume: The volume it plays at, from 0 to 1.
        config: The settings, read as it's played so a save is used at once.
    """
    if name != "success_chime.wav":
        return volume
    return min(1.0, volume * config.section("sounds").get("chime_loudness", 100) / 100)


def of_setting(setting) -> Optional[str]:
    """The name of the sound a setting chooses, e.g. "alarm_sound.wav" for "alarm_sound", or None."""
    return next((name for name, choice in CHOICES.items() if choice.setting == setting), None)
