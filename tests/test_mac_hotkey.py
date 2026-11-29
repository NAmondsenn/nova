"""
Mac Hotkey Test
Checks the Mac's shortcut: the modifiers and keys as Carbon numbers them, and that the
shortcut is registered one at a time, refused when the Mac can't have it, and calls on_press
when pressed. Carbon itself is a fake, so this runs anywhere.
"""

import pytest

from voice_assistant import shortcut
from voice_assistant.mac_hotkey import HOTKEY_EXISTS, Hotkey, carbon_modifiers, key_code


class FakeCarbon:
    """Carbon's hotkey calls: answers each register with the next of its answers, 0 once out."""

    def __init__(self, answers=()):
        self.answers = list(answers)
        self.calls = []
        self.callback = None

    def install(self, callback):
        self.calls.append(("install",))
        self.callback = callback

    def register(self, code, flags):
        self.calls.append(("register", code, flags))
        status = self.answers.pop(0) if self.answers else 0
        return status, f"ref{len(self.calls)}"

    def unregister(self, ref):
        self.calls.append(("unregister", ref))

    def remove(self):
        self.calls.append(("remove",))


def test_the_modifiers_are_carbons():
    assert carbon_modifiers(("ctrl", "alt")) == 0x1800
    assert carbon_modifiers(("win",)) == 0x0100
    with pytest.raises(ValueError):
        carbon_modifiers(("fn",))


def test_every_key_but_f21_to_f24_has_a_code():
    missing = {"f21", "f22", "f23", "f24"}
    for key in shortcut.KEYS:
        if key in missing:
            assert key_code(key) is None
        else:
            assert isinstance(key_code(key), int), key
    assert key_code("n") == 45
    assert key_code("space") == 49
    assert key_code("f1") == 122


def test_a_key_the_mac_has_not_is_refused():
    carbon = FakeCarbon()
    assert Hotkey(lambda: None, carbon=carbon).register(("ctrl",), "f21") is False
    assert [call for call in carbon.calls if call[0] == "register"] == []


def test_a_hotkey_already_registered_is_taken():
    carbon = FakeCarbon(answers=[HOTKEY_EXISTS])
    hotkey = Hotkey(lambda: None, carbon=carbon)

    assert hotkey.register(("ctrl", "alt"), "n") is False
    assert hotkey.register(("ctrl", "alt"), "m") is True
    assert [call for call in carbon.calls if call[0] == "unregister"] == []
    assert carbon.calls[-1] == ("register", 46, 0x1800)


def test_a_new_shortcut_lets_the_old_one_go():
    carbon = FakeCarbon()
    hotkey = Hotkey(lambda: None, carbon=carbon)

    assert hotkey.register(("ctrl", "alt"), "n") is True
    first = carbon.calls[-1]
    assert first == ("register", 45, 0x1800)
    assert hotkey.register(("win", "shift"), "space") is True
    assert carbon.calls[-2:] == [("unregister", "ref2"), ("register", 49, 0x0300)]

    hotkey.close()
    assert carbon.calls[-2:] == [("unregister", "ref4"), ("remove",)]


def test_a_press_calls_on_press():
    presses = []
    carbon = FakeCarbon()
    hotkey = Hotkey(lambda: presses.append(1), carbon=carbon)
    hotkey.register(("ctrl", "alt"), "n")

    carbon.callback()
    assert presses == [1]


def test_a_shortcut_whose_letting_go_fails_is_still_held():
    class StuckCarbon(FakeCarbon):
        def unregister(self, ref):
            super().unregister(ref)
            if len(self.calls) == 3:
                raise TimeoutError("busy")

    carbon = StuckCarbon()
    hotkey = Hotkey(lambda: None, carbon=carbon)
    hotkey.register(("ctrl",), "n")
    with pytest.raises(TimeoutError):
        hotkey.unregister()
    hotkey.unregister()
    assert [call for call in carbon.calls if call[0] == "unregister"] == [("unregister", "ref2")] * 2
