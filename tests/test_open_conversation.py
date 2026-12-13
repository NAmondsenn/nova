"""
Tests for open_conversation.py: whether a conversation is on, where, and the facts which
end it.
"""

from datetime import datetime

from voice_assistant import open_conversation
from voice_assistant.open_conversation import OpenConversation

SETTINGS = {"enabled": True, "idle_minutes": 5, "bigger_model": "claude-sonnet-5-5", "history_exchanges": 100}


class Clock:
    """A time to move by hand."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def kept(given):
    """A hook which keeps the exchanges it's handed, without the conversation's number."""
    return lambda exchanges, number: given.append(exchanges)


def make(settings=None, ended=None, answered=None):
    """Returns a conversation on a clock of its own, with the clock and the settings it reads."""
    clock = Clock()
    settings = dict(SETTINGS) if settings is None else settings
    return OpenConversation(lambda: settings, now=clock, ended=ended, answered=answered), clock, settings


def test_start_and_end():
    conversation, _, settings = make()
    assert conversation.satellite is None
    assert not conversation.on_at("pc")
    assert conversation.start("pc") == "started"
    assert conversation.satellite == "pc"
    assert conversation.on_at("pc")
    assert not conversation.on_at("bedroom")
    assert not conversation.on_at(None)
    assert conversation.start("pc") == "already here"
    assert conversation.start("bedroom") == "elsewhere"
    assert conversation.satellite == "pc"
    assert conversation.end("said") is True
    assert conversation.end("said") is False
    assert conversation.satellite is None
    settings["enabled"] = False
    assert conversation.start("pc") == "off"
    assert conversation.satellite is None


def test_changed_is_called_as_a_conversation_starts_and_as_it_ends():
    called = []
    conversation = OpenConversation(lambda: dict(SETTINGS), changed=lambda: called.append(conversation.satellite))
    conversation.start("pc")
    # Not again for one which is on already, or elsewhere, or when none is on to end.
    conversation.start("pc")
    conversation.start("bedroom")
    assert called == ["pc"]
    conversation.end("said", satellite="bedroom")
    assert called == ["pc"]
    conversation.end("said")
    conversation.end("said")
    # Seen from the hook, the conversation has already ended.
    assert called == ["pc", None]


def test_changed_isnt_called_for_a_conversation_which_is_off_and_a_failing_one_cant_stop_it():
    called = []
    conversation = OpenConversation(lambda: {"enabled": False}, changed=lambda: called.append(1))
    assert conversation.start("pc") == "off"
    assert called == []

    def failing():
        raise RuntimeError("no")

    conversation = OpenConversation(lambda: dict(SETTINGS), changed=failing)
    assert conversation.start("pc") == "started"
    assert conversation.end("said") is True
    assert conversation.satellite is None


def test_enabled_is_read_as_it_is_set_now():
    conversation, _, settings = make()
    assert conversation.enabled
    settings["enabled"] = False
    assert not conversation.enabled
    # Missing means on, as start() has it.
    del settings["enabled"]
    assert conversation.enabled


def test_only_answered_turns_put_off_the_idle_end():
    conversation, clock, _ = make()
    assert conversation.idle_in() == float("inf")
    conversation.start("pc")
    assert conversation.idle_in() == 300
    clock.now += 100
    assert conversation.idle_in() == 200
    conversation.answered("hello", "hi", "claude-haiku-5-5")
    assert conversation.idle_in() == 300
    clock.now += 100
    conversation.not_for_nova()
    assert conversation.idle_in() == 200
    clock.now += 250
    assert conversation.idle_in() < 0


def test_three_turns_not_for_nova_in_a_row_end_it():
    conversation, _, _ = make()
    assert not conversation.not_for_nova()
    conversation.start("pc")
    assert [conversation.not_for_nova() for _ in range(open_conversation.NOT_FOR_ME_MOST)] == [False, False, True]
    # A turn Nova answered starts the count again.
    conversation.not_for_nova()
    conversation.answered("hello", "hi", "claude-haiku-5-5")
    assert [conversation.not_for_nova() for _ in range(3)] == [False, False, True]


def test_the_bigger_model_stays_until_moved_down_or_the_end():
    conversation, _, _ = make()
    conversation.start("pc")
    assert not conversation.bigger
    assert conversation.model("h") == "h"
    conversation.move_up("pc")
    assert conversation.model("h") == "claude-sonnet-5-5"
    conversation.answered("plan it", "here", "claude-sonnet-5-5")
    assert conversation.model("h") == "claude-sonnet-5-5"
    conversation.move_down("pc")
    assert conversation.model("h") == "h"
    conversation.move_up("pc")
    conversation.end("said")
    conversation.start("pc")
    assert not conversation.bigger
    assert conversation.model("h") == "h"


def test_the_bigger_model_is_the_one_set_now():
    conversation, _, settings = make()
    conversation.start("pc")
    conversation.move_up("pc")
    settings["bigger_model"] = "claude-opus-5-5"
    assert conversation.model("h") == "claude-opus-5-5"


def test_ended_gets_the_whole_conversation_once():
    given = []
    conversation, _, _ = make(ended=kept(given))
    # Nothing is on, so nothing is noted or handed over.
    conversation.answered("lost", "lost", "claude-haiku-5-5")
    assert conversation.end("said") is False
    assert given == []
    conversation.start("pc")
    conversation.answered("one", "1", "claude-haiku-5-5")
    conversation.answered("two", "2", "claude-haiku-5-5")
    conversation.move_up("pc")
    conversation.answered("three", "3", "claude-sonnet-5-5")
    assert conversation.end("said") is True
    assert conversation.end("said") is False
    assert len(given) == 1
    assert [(e["user"], e["assistant"], e["model"]) for e in given[0]] == [
        ("one", "1", "claude-haiku-5-5"), ("two", "2", "claude-haiku-5-5"), ("three", "3", "claude-sonnet-5-5")]
    # Each says when, as a wall-clock time which reads back.
    assert all(isinstance(datetime.fromisoformat(e["at"]), datetime) for e in given[0])
    # A new conversation starts with none of it.
    conversation.start("pc")
    conversation.end("idle")
    assert given[1] == []


def test_it_says_when_the_last_conversation_ended():
    conversation, clock, _ = make()
    assert conversation.ended_at("pc") is None
    conversation.start("pc")
    clock.now += 600
    # Ended from another satellite's session, which leaves it be - nothing has ended.
    assert conversation.end("gone", satellite="bedroom") is False
    assert conversation.ended_at("pc") is None
    assert conversation.end("said") is True
    assert conversation.ended_at("pc") == 1600.0
    clock.now += 60
    assert conversation.ended_at("pc") == 1600.0


def test_each_satellite_has_its_own_end():
    conversation, clock, _ = make()
    conversation.start("pc")
    conversation.end("idle")
    clock.now += 1200
    conversation.start("bedroom")
    conversation.end("said")
    assert (conversation.ended_at("pc"), conversation.ended_at("bedroom")) == (1000.0, 2200.0)
    assert conversation.ended_at("kitchen") is None


def test_ended_is_called_outside_the_lock_and_a_failure_doesnt_stop_the_end(caplog):
    def fail(exchanges, number):
        # Asking again from inside would wait for ever if the lock were still held.
        assert conversation.satellite is None
        raise RuntimeError("secret detail")

    conversation, _, _ = make(ended=fail)
    conversation.start("pc")
    assert conversation.end("said") is True
    assert conversation.satellite is None
    assert conversation.start("pc") == "started"
    # Logged by its type, as what it says may be what was said.
    assert "RuntimeError" in caplog.text
    assert "secret detail" not in caplog.text


def test_only_the_most_recent_exchanges_are_kept():
    given = []
    conversation, _, settings = make(ended=kept(given))
    settings["history_exchanges"] = 3
    conversation.start("pc")
    for number in range(5):
        conversation.answered(str(number), "reply", "claude-haiku-5-5")
    conversation.end("said")
    assert [e["user"] for e in given[0]] == ["2", "3", "4"]


def test_a_changed_setting_is_used_at_once():
    conversation, _, settings = make()
    conversation.start("pc")
    assert conversation.idle_in() == 300
    settings["idle_minutes"] = 1
    assert conversation.idle_in() == 60


def test_a_late_move_up_after_the_end_doesnt_leave_the_bigger_model_on():
    conversation, _, _ = make()
    conversation.start("pc")
    conversation.end("idle")
    # A turn still being answered when the conversation ended.
    assert not conversation.move_up("pc")
    assert not conversation.bigger
    assert conversation.model("h") == "h"
    conversation.start("pc")
    assert not conversation.bigger
    assert conversation.model("h") == "h"


def test_a_late_turn_from_another_satellite_isnt_noted_in_this_conversation():
    given = []
    conversation, clock, _ = make(ended=kept(given))
    conversation.start("pc")
    clock.now += 100
    conversation.answered("old", "reply", "claude-haiku-5-5", satellite="pi")
    assert conversation.idle_in() == 200
    assert [conversation.not_for_nova(satellite="pi") for _ in range(3)] == [False, False, False]
    # Where it is on, they count as they do without saying where.
    assert [conversation.not_for_nova(satellite="pc") for _ in range(3)] == [False, False, True]
    conversation.answered("new", "reply", "claude-haiku-5-5", satellite="pc")
    assert conversation.idle_in() == 300
    conversation.end("said")
    assert [e["user"] for e in given[0]] == ["new"]


def test_a_late_turn_of_the_conversation_before_at_the_same_satellite_is_told_apart_by_its_number():
    # A turn still being answered when its conversation ended and another began at the same satellite: only
    # the conversation's number tells them apart, and what it asks for must not fall to the next one.
    given, noted = [], []
    conversation, clock, _ = make(ended=kept(given), answered=kept(noted))
    conversation.start("pc")
    first = conversation.number_at("pc")
    conversation.end("switch")
    conversation.start("pc")
    second = conversation.number_at("pc")
    clock.now += 100

    conversation.answered("late", "reply", "claude-haiku-5-5", satellite="pc", number=first)
    assert conversation.idle_in() == 200 and noted == []
    assert [conversation.not_for_nova(satellite="pc", number=first) for _ in range(3)] == [False, False, False]
    assert not conversation.move_up("pc", number=first) and not conversation.bigger
    assert conversation.end("said", satellite="pc", number=first) is False and conversation.on_at("pc")

    # A turn of the one which is on counts as it does without a number.
    conversation.answered("new", "reply", "claude-haiku-5-5", satellite="pc", number=second)
    assert conversation.idle_in() == 300 and len(noted) == 1
    assert conversation.move_up("pc", number=second) and conversation.bigger
    assert not conversation.move_down("pc", number=first) and conversation.bigger
    assert conversation.move_down("pc", number=second) and not conversation.bigger
    assert [conversation.not_for_nova(satellite="pc", number=second) for _ in range(3)] == [False, False, True]
    assert conversation.end("said", satellite="pc", number=second) is True
    assert [e["user"] for e in given[-1]] == ["new"]


def test_an_end_for_another_satellite_ends_nothing():
    # The Pi going, say, just as a conversation starts at the PC.
    given = []
    conversation, _, _ = make(ended=kept(given))
    conversation.start("pc")
    assert conversation.end("gone", satellite="pi") is False
    assert conversation.on_at("pc") and given == []
    assert conversation.end("gone", satellite="pc") is True
    assert conversation.satellite is None and given == [[]]


def test_a_move_for_another_satellite_than_the_one_its_on_at_does_nothing():
    conversation, _, _ = make()
    conversation.start("pc")
    # A turn heard at the Pi, whose conversation ended while it was answered - and another began at the PC.
    assert not conversation.move_up("pi") and not conversation.move_up(None)
    assert not conversation.bigger
    assert conversation.move_up("pc") and conversation.bigger
    assert not conversation.move_down("pi") and conversation.bigger
    assert conversation.move_down("pc") and not conversation.bigger


def test_answered_hook_gets_exchanges_so_far():
    given = []
    conversation, _, _ = make(answered=kept(given))
    conversation.start("pc")
    conversation.answered("one", "reply one", "claude-haiku-5-5")
    conversation.answered("two", "reply two", "claude-sonnet-5-5")
    assert [len(g) for g in given] == [1, 2]
    assert [e["user"] for e in given[1]] == ["one", "two"]
    assert set(given[1][1]) == {"user", "assistant", "at", "model"}
    assert given[1][1]["model"] == "claude-sonnet-5-5"
    # A copy: what the hook keeps isn't changed by the next turn.
    assert len(given[0]) == 1


def test_answered_hook_failure_does_not_stop_the_turn(caplog):
    def fail(exchanges, number):
        # Asking again from inside would wait for ever if the lock were still held.
        assert conversation.idle_in() >= 0
        raise RuntimeError("secret detail")

    conversation, clock, _ = make(answered=fail)
    conversation.start("pc")
    before = conversation.idle_in()
    clock.now += 100
    assert conversation.idle_in() == before - 100
    conversation.answered("one", "reply", "claude-haiku-5-5")
    # Reset by the turn, though the hook failed.
    assert conversation.idle_in() == before
    given = []
    conversation._ended = kept(given)
    conversation.end("said")
    assert [e["user"] for e in given[0]] == ["one"]
    # Logged by its type, as what it says may be what was said.
    assert "RuntimeError" in caplog.text
    assert "secret detail" not in caplog.text


def test_answered_hook_not_called_for_another_satellite():
    given = []
    conversation, _, _ = make(answered=kept(given))
    # None on.
    conversation.answered("early", "reply", "claude-haiku-5-5")
    conversation.start("pc")
    conversation.answered("late", "reply", "claude-haiku-5-5", satellite="pi")
    assert given == []


def test_each_conversation_has_its_own_number_which_the_hooks_are_handed():
    given = []
    conversation, _, _ = make(answered=lambda exchanges, number: given.append(("answered", number)),
                              ended=lambda exchanges, number: given.append(("ended", number)))
    assert conversation.number_at("pc") is None
    conversation.start("pc")
    first = conversation.number_at("pc")
    assert first is not None
    assert conversation.number_at("pi") is None and conversation.number_at(None) is None
    conversation.answered("one", "reply", "claude-haiku-5-5")
    conversation.end("said")
    # Gone with the conversation, and never given again.
    assert conversation.number_at("pc") is None
    conversation.start("pc")
    second = conversation.number_at("pc")
    assert second != first
    conversation.end("idle")
    assert given == [("answered", first), ("ended", first), ("ended", second)]
