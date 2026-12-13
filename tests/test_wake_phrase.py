"""
Wake Phrase Test
Checks the wake word is taken off the front of what speech-to-text heard.
"""

import pytest

from voice_assistant.wake_phrase import only_wake_word, strip_wake_word


@pytest.mark.parametrize("heard, meant", [
    ("Hey Nova, what time is it?", "What time is it?"),
    ("Nova. Stop.", "Stop."),
    ("nova stop", "Stop"),
    # Only the wake word, which is all Nemotron sometimes hears of "Nova, pause." -
    # heard again, rather than asked of Claude (see speech_to_text.py).
    ("Hey, Nova.", ""),
    ("Nova", ""),
    ("Turn over.", ""),
    ("What time is it?", "What time is it?"),
    # Only taken off the front, and only as a whole word.
    ("What's a nova?", "What's a nova?"),
    ("Novak Djokovic's age", "Novak Djokovic's age"),
    # The end of the wake word, misheard - all heard on the Pi.
    ("In Nova, what's the weather?", "What's the weather?"),
    ("Turn over, set a one minute timer.", "Set a one minute timer."),
    ("Get over. Cancel that alarm I just set.", "Cancel that alarm I just set."),
    # Only with punctuation straight after, so a real "over" is left alone.
    ("Over the weekend, remind me to call mum.", "Over the weekend, remind me to call mum."),
    ("I'm over it.", "I'm over it."),
])
def test_the_wake_word_is_taken_off_the_front_of_a_transcription(heard, meant):
    assert strip_wake_word(heard, "Hey Nova") == meant


@pytest.mark.parametrize("heard", ["Nova.", "Hey, Nova.", "Novo.", "Noble.", "Um, Nova.", "Hey Novo, er.", "Turn over.",
                                   "over", "Over"])
def test_only_the_wake_word_is_found_even_misheard_or_with_filler(heard):
    assert only_wake_word(heard, "Hey Nova")


@pytest.mark.parametrize("heard", ["", "Hey.", "Um.", "No.", "Nova, pause.", "Noble was fine.", "Norfolk.",
                                   "What's a nova?", "Noble Rot.", "November.",
                                   "Over the weekend.", "Turn over", "I'm over it."])
def test_anything_more_isnt_only_the_wake_word(heard):
    assert not only_wake_word(heard, "Hey Nova")


def test_another_wake_word_has_no_mishearings():
    assert only_wake_word("Jarvis.", "Hey Jarvis")
    assert not only_wake_word("Noble.", "Hey Jarvis")


# With no wake word said first: a turn of a conversation, an answer to a question, a press

@pytest.mark.parametrize("heard", ["Goodbye, Nova.", "Goodbye Nova.", "Stop, Nova.", "No, Nova.", "Yes, Nova.",
                                   "Start over.", "Game over.", "Over.", "Move over, please.", "Noble."])
def test_with_no_wake_word_said_first_a_word_before_nova_or_over_is_the_users_own(heard):
    # Nothing in front of the words can be the end of a wake word misheard, as none was said.
    assert strip_wake_word(heard, "Hey Nova", misheard=False) == heard
    assert not only_wake_word(heard, "Hey Nova", misheard=False)


@pytest.mark.parametrize("heard, meant", [("Hey Nova, what time is it?", "What time is it?"),
                                          ("Nova. Stop.", "Stop."), ("Hey, Nova.", ""), ("Nova", "")])
def test_with_no_wake_word_said_first_a_whole_one_in_front_is_still_taken_off(heard, meant):
    # Said out of habit between a conversation's turns.
    assert strip_wake_word(heard, "Hey Nova", misheard=False) == meant


@pytest.mark.parametrize("heard", ["Nova.", "Hey, Nova.", "Um, Nova."])
def test_with_no_wake_word_said_first_only_the_wake_word_itself_is_still_only_that(heard):
    assert only_wake_word(heard, "Hey Nova", misheard=False)
