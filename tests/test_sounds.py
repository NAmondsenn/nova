"""
Sounds Test
Checks which file plays for each choice of a sound: that every choice has one, that the first
is what a new install uses, and that anything which isn't a choice plays the sound's own.
"""

import os

import pytest

from voice_assistant import paths, sounds
from voice_assistant.config import CHOICES, Config

EVERY = [(name, option) for name, choice in sounds.CHOICES.items() for option in choice.options]


@pytest.mark.parametrize("name, option", EVERY)
def test_every_choice_is_a_file_of_its_own(name, option):
    assert os.path.exists(os.path.join(paths.SOUNDS_DIR, sounds.file_of(name, option)))
    assert len({sounds.file_of(name, each) for each in sounds.CHOICES[name].options}) == 3


@pytest.mark.parametrize("name", list(sounds.CHOICES))
def test_a_new_install_plays_the_first_choice_and_a_saved_one_is_used_at_once(name):
    config = Config(path="/nowhere/config.yaml", quiet=True)
    choice = sounds.CHOICES[name]
    assert config.section("sounds")[choice.setting] == choice.options[0]
    assert sounds.chosen(name, config) == name
    assert CHOICES[("sounds", choice.setting)] == choice.options
    config.apply({("sounds", choice.setting): choice.options[1]})
    assert sounds.chosen(name, config) == name.replace(".wav", ".b.wav")


def test_only_the_chime_is_louder_or_quieter_than_novas_volume_and_never_past_full():
    config = Config(path="/nowhere/config.yaml", quiet=True)
    assert sounds.volume_of("success_chime.wav", 0.5, config) == 0.5
    config.apply({("sounds", "chime_loudness"): 150})
    assert sounds.volume_of("success_chime.wav", 0.5, config) == 0.75
    assert sounds.volume_of("success_chime.wav", 0.8, config) == 1.0
    assert sounds.volume_of("listening.wav", 0.5, config) == 0.5


def test_what_isnt_a_choice_plays_the_sounds_own_file():
    # An alarm must ring whatever the settings say.
    assert sounds.file_of("alarm_sound.wav", "a brass band") == sounds.file_of("alarm_sound.wav", None) == "alarm_sound.wav"
    assert sounds.file_of("listening.wav", "calm bell") == "listening.wav"
    assert sounds.of_setting("alarm_sound") == "alarm_sound.wav" and sounds.of_setting("chime_enabled") is None
