"""
Mac App Test
Checks Nova's icon in the Mac's menu bar: a click and a press of the shortcut come out of
wait as the tray expects, a wake ends a wait at once, the menu is built from the items with
the registered shortcut beside Listen, the chosen id comes back, and destroy takes the icon
away and lets the shortcut go. None of it needs a Mac: AppKit's side and Carbon's hotkey
are fakes here.
"""

import threading
import time

import pytest

from voice_assistant import mac_app
from voice_assistant.app_menu import AppState, items
from voice_assistant.mac_app import StatusItem, key_equivalent

CTRL = 1 << 18
OPTION = 1 << 19
SHIFT = 1 << 17
COMMAND = 1 << 20

READY = AppState(connected=True, mic_muted=True, playing=False, shortcut="Ctrl+Alt+N", page=False,
                 at_logon=True, mac=True)


class FakeAppKit:
    """Stands in for _AppKitStatus: keeps what it was asked and gives back the line chosen."""

    def __init__(self):
        self.log = []
        self.on_click = None
        self.choice = None
        self.lines = None

    def start(self, on_click):
        self.log.append("start")
        self.on_click = on_click

    def show(self, icon_path, hover):
        self.log.append(("show", icon_path, hover))

    def menu(self, lines):
        self.lines = lines
        return self.choice

    def remove(self):
        self.log.append("remove")


class FakeHotkey:
    """Stands in for mac_hotkey.Hotkey, made with the press to call."""

    def __init__(self, on_press):
        self.on_press = on_press
        self.held = None
        self.refuse = False
        self.closed = False

    def register(self, modifiers, key):
        self.held = None
        if self.refuse:
            return False
        self.held = (modifiers, key)
        return True

    def unregister(self):
        self.held = None

    def close(self):
        self.held = None
        self.closed = True


@pytest.fixture
def made():
    """A StatusItem on fakes, with the fakes."""
    appkit = FakeAppKit()
    hotkeys = []

    def hotkey(on_press):
        hotkeys.append(FakeHotkey(on_press))
        return hotkeys[-1]

    item = StatusItem(appkit=appkit, hotkey=hotkey)
    return item, appkit, hotkeys[0]


def test_a_click_is_a_click_event(made):
    item, appkit, hotkey = made
    assert appkit.log == ["start"]
    appkit.on_click()
    assert item.wait(1) == ["click"]


def test_a_press_is_a_shortcut_event(made):
    item, appkit, hotkey = made
    hotkey.on_press()
    hotkey.on_press()
    assert item.wait(1) == ["shortcut", "shortcut"]


def test_wake_ends_a_wait_at_once(made):
    item, appkit, hotkey = made
    threading.Timer(0.05, item.wake).start()
    start = time.monotonic()
    assert item.wait(5) == []
    assert time.monotonic() - start < 1
    # A wake with no wait under way ends the next one.
    item.wake()
    start = time.monotonic()
    assert item.wait(5) == []
    assert time.monotonic() - start < 1


def test_a_wait_with_nothing_comes_back_after_its_time(made):
    item, appkit, hotkey = made
    start = time.monotonic()
    assert item.wait(0.1) == []
    assert time.monotonic() - start >= 0.09


def test_show_passes_on_the_icon_and_the_hover_text(made):
    item, appkit, hotkey = made
    item.show("icons/nova-muted.png", "Nova: microphone muted")
    assert appkit.log[-1] == ("show", "icons/nova-muted.png", "Nova: microphone muted")


def test_the_menu_is_built_from_the_items(made, monkeypatch):
    item, appkit, hotkey = made
    waits = []
    real = mac_app.mac_main.on_main

    def on_main(work, wait=5):
        waits.append(wait)
        return real(work, wait)

    monkeypatch.setattr(mac_app.mac_main, "on_main", on_main)
    item.menu(items(READY))
    assert appkit.lines == [
        ("Listen", None, False, True),
        ("Play", None, False, True),
        ("Next", None, False, True),
        ("Mute microphone", None, True, True),
        None,
        ("Settings", None, False, False),
        ("Start at login", None, True, True),
        ("Restart Nova", None, False, True),
        ("Quit", None, False, True),
    ]
    # The menu holds the main thread for as long as it is open, so it is waited for.
    assert waits == [None]


def test_listen_carries_the_registered_shortcut(made):
    item, appkit, hotkey = made
    assert key_equivalent(("ctrl", "alt"), "n") == ("n", CTRL | OPTION)
    assert item.register(("ctrl", "alt"), "n") is True
    assert hotkey.held == (("ctrl", "alt"), "n")
    item.menu(items(READY))
    assert appkit.lines[0] == ("Listen", ("n", CTRL | OPTION), False, True)
    # Only Listen has it.
    assert all(line is None or line[1] is None for line in appkit.lines[1:])
    item.unregister()
    assert hotkey.held is None
    item.menu(items(READY))
    assert appkit.lines[0] == ("Listen", None, False, True)


def test_a_refused_shortcut_is_not_shown(made):
    item, appkit, hotkey = made
    item.register(("ctrl", "alt"), "n")
    hotkey.refuse = True
    assert item.register(("win",), "space") is False
    item.menu(items(READY))
    assert appkit.lines[0] == ("Listen", None, False, True)


def test_without_a_hotkey_the_icon_stays_and_the_shortcut_is_refused(caplog):
    appkit = FakeAppKit()

    def hotkey(on_press):
        raise OSError("no Carbon")

    item = StatusItem(appkit=appkit, hotkey=hotkey)
    assert appkit.log == ["start"]
    assert item.register(("ctrl", "alt"), "n") is False
    item.unregister()
    item.destroy()
    assert appkit.log[-1] == "remove"
    assert "shortcut" in caplog.text


def test_the_chosen_id_comes_back(made):
    item, appkit, hotkey = made
    menu_items = items(READY)
    appkit.choice = [entry.id for entry in menu_items].index("settings")
    assert item.menu(menu_items) == "settings"
    appkit.choice = None
    assert item.menu(menu_items) is None


def test_destroy_removes_the_icon_and_lets_the_shortcut_go(made):
    item, appkit, hotkey = made
    item.register(("ctrl", "alt"), "n")
    item.destroy()
    assert appkit.log[-1] == "remove"
    assert hotkey.closed
    assert hotkey.held is None


def test_destroy_takes_the_icon_away_even_if_the_hotkey_fails(made):
    item, appkit, hotkey = made

    def failing():
        raise TimeoutError("main thread busy")

    hotkey.close = failing
    item.destroy()
    assert appkit.log[-1] == "remove"


def test_key_equivalent_for_function_keys_and_space():
    assert key_equivalent((), "f5") == (chr(0xF708), 0)
    assert key_equivalent((), "f1") == (chr(0xF704), 0)
    assert key_equivalent(("shift",), "f20") == (chr(0xF704 + 19), SHIFT)
    assert key_equivalent(("win",), "space") == (" ", COMMAND)
    assert key_equivalent(("ctrl", "alt", "shift", "win"), "7") == ("7", CTRL | OPTION | SHIFT | COMMAND)
    assert key_equivalent((), "f21") is None
    assert key_equivalent((), "f24") is None
    with pytest.raises(ValueError):
        key_equivalent(("hyper",), "n")
