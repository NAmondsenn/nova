"""
Mac Orb Test
Checks Nova's orb on the Mac's screen: AppKit's points, counted from the bottom-left, turn
into the top-left pixels ScreenOrb places the orb in and back, a frame reaches AppKit's side
as the BGRA bytes orb_drawing made, and a frame the main thread doesn't take in time is given
up on rather than waited for. None of it needs a Mac: AppKit's side is a fake here.
"""

import sys
import threading
import time
import types

import numpy as np
import pytest

from voice_assistant import mac_main, mac_orb
from voice_assistant.mac_orb import BITMAP_INFO, OrbWindow, window_rect, work_area_pixels

# A 1512 x 982 point screen at scale 2 (a 14-inch MacBook Pro), its menu bar 24 points tall
# and its Dock 60.
FRAME = (0.0, 0.0, 1512.0, 982.0)
VISIBLE = (0.0, 60.0, 1512.0, 982.0 - 24.0 - 60.0)


class FakeAppKit:
    """Stands in for _AppKitOrb: keeps what it was asked and gives back the screen above."""

    def __init__(self):
        self.log = []

    def make(self):
        self.log.append("make")

    def screen(self):
        return FRAME, VISIBLE, 2.0

    def put(self, data, width, height, bitmap_info, rect):
        self.log.append(("put", data, width, height, bitmap_info, rect))

    def hide(self):
        self.log.append("hide")

    def close(self):
        self.log.append("close")


@pytest.fixture
def off_main(monkeypatch):
    """Has on_main hand work to another thread, as it does from the orb's own thread."""
    monkeypatch.setattr(mac_main, "_is_main", lambda: False)
    monkeypatch.setattr(mac_main, "_post", lambda work: threading.Thread(target=work).start())


def test_the_work_area_is_top_left_pixels():
    assert work_area_pixels(FRAME, VISIBLE, 2.0) == (0, 48, 3024, 1844)


def test_a_put_lands_where_place_said():
    assert window_rect(982, 2.0, 100, 200, 128) == (50.0, 982 - 100 - 64, 64.0, 64.0)


def test_the_window_has_the_screen_it_measures(off_main):
    window = OrbWindow(appkit=FakeAppKit())
    assert window.dpi_scale() == 2.0
    assert window.work_area() == (0, 48, 3024, 1844)


def test_a_frame_is_handed_over_as_bgra(off_main):
    appkit = FakeAppKit()
    window = OrbWindow(appkit=appkit)
    frame = np.arange(6 * 6 * 4, dtype=np.uint8).reshape(6, 6, 4)

    window.put(frame, 100, 200)

    assert appkit.log[0] == "make"
    assert appkit.log[1] == ("put", frame.tobytes(), 6, 6, BITMAP_INFO, window_rect(982.0, 2.0, 100, 200, 6))
    assert BITMAP_INFO == 0x2002


def test_hide_pump_and_destroy_reach_appkit(off_main):
    appkit = FakeAppKit()
    window = OrbWindow(appkit=appkit)
    window.pump()
    window.hide()
    window.destroy()
    assert appkit.log == ["make", "hide", "close"]


def test_a_frame_the_main_thread_doesnt_take_raises_timeout(off_main, monkeypatch):
    window = OrbWindow(appkit=FakeAppKit())
    monkeypatch.setattr(mac_main, "_post", lambda work: None)
    frame = np.zeros((4, 4, 4), dtype=np.uint8)

    started = time.monotonic()
    with pytest.raises(TimeoutError):
        window.put(frame, 0, 0)
    assert time.monotonic() - started < 1.5
    assert mac_orb.PUT_WAIT == 1.0


def test_a_frame_which_isnt_square_is_refused(off_main):
    appkit = FakeAppKit()
    window = OrbWindow(appkit=appkit)
    with pytest.raises(ValueError):
        window.put(np.zeros((4, 6, 4), dtype=np.uint8), 0, 0)
    assert appkit.log == ["make"]


def test_destroy_waits_no_longer_than_a_frame(off_main, monkeypatch):
    window = OrbWindow(appkit=FakeAppKit())
    monkeypatch.setattr(mac_main, "_post", lambda work: None)
    monkeypatch.setattr(mac_orb, "PUT_WAIT", 0.2)

    started = time.monotonic()
    with pytest.raises(TimeoutError):
        window.destroy()
    assert time.monotonic() - started < 1


class _Noted:
    """A stand-in for an AppKit or Quartz object: notes every call made of it in a shared journal."""

    def __init__(self, name, journal):
        self._name, self._journal = name, journal

    def __getattr__(self, method):
        def call(*args):
            self._journal.append((self._name, method))
        return call


@pytest.fixture
def appkit_modules(monkeypatch):
    """Fake AppKit, Quartz and Foundation modules for _AppKitOrb, and the journal of what was asked of them."""
    journal = []
    view = _Noted("view", journal)
    view.contentView = None
    layer = _Noted("layer", journal)

    class NSWindow(_Noted):
        @classmethod
        def alloc(cls):
            return cls("window", journal)

        def initWithContentRect_styleMask_backing_defer_(self, *args):
            return self

        def contentView(self):
            return view

    appkit = types.SimpleNamespace(
        NSWindow=NSWindow, NSWindowStyleMaskBorderless=0, NSBackingStoreBuffered=2,
        NSColor=types.SimpleNamespace(clearColor=lambda: "clear"))
    quartz = types.SimpleNamespace(
        CALayer=types.SimpleNamespace(layer=lambda: layer),
        CGColorSpaceCreateWithName=lambda name: "srgb", kCGColorSpaceSRGB="sRGB",
        CGDataProviderCreateWithCFData=lambda data: "provider",
        CGImageCreate=lambda *args: "image", kCGRenderingIntentDefault=0,
        CATransaction=_Noted("transaction", journal))
    class ProcessInfo:
        def beginActivityWithOptions_reason_(self, options, reason):
            journal.append(("process", "begin"))
            return "activity"

        def endActivity_(self, activity):
            journal.append(("process", "end"))

    process = ProcessInfo()
    foundation = types.SimpleNamespace(
        NSData=types.SimpleNamespace(dataWithBytes_length_=lambda data, size: data),
        NSProcessInfo=types.SimpleNamespace(processInfo=lambda: process),
        NSActivityUserInitiatedAllowingIdleSystemSleep=0x00EFFFFF, NSActivityLatencyCritical=0xFF00000000)
    monkeypatch.setitem(sys.modules, "AppKit", appkit)
    monkeypatch.setitem(sys.modules, "Quartz", quartz)
    monkeypatch.setitem(sys.modules, "Foundation", foundation)
    monkeypatch.setattr(mac_orb, "_window_cls", None)
    return journal


def test_the_view_hosts_a_layer_of_the_orbs_own(appkit_modules):
    orb = mac_orb._AppKitOrb()
    orb.make()
    # Layer-hosting: the layer is given to the view before the view is told to want one,
    # so AppKit leaves its contents to the orb.
    assert appkit_modules.index(("view", "setLayer_")) < appkit_modules.index(("view", "setWantsLayer_"))
    assert orb._layer is not None and orb._layer._name == "layer"


def test_a_frame_moves_the_window_before_its_contents_change(appkit_modules):
    orb = mac_orb._AppKitOrb()
    orb.make()
    appkit_modules.clear()
    orb.put(b"\0" * 16, 2, 2, BITMAP_INFO, (0.0, 0.0, 1.0, 1.0))
    assert appkit_modules.index(("window", "setFrame_display_")) < appkit_modules.index(("layer", "setContents_"))
    assert appkit_modules[-2:] == [("window", "orderFrontRegardless"), ("process", "begin")]


def test_app_nap_is_held_off_only_while_the_orb_shows(appkit_modules):
    # Nova lives in the menu bar, which macOS may nap, stretching the waits between frames.
    orb = mac_orb._AppKitOrb()
    orb.make()
    for _ in range(3):
        orb.put(b"\0" * 16, 2, 2, BITMAP_INFO, (0.0, 0.0, 1.0, 1.0))
    assert appkit_modules.count(("process", "begin")) == 1
    orb.hide()
    orb.hide()
    assert appkit_modules.count(("process", "end")) == 1
    orb.put(b"\0" * 16, 2, 2, BITMAP_INFO, (0.0, 0.0, 1.0, 1.0))
    orb.close()
    assert appkit_modules.count(("process", "begin")) == 2 and appkit_modules.count(("process", "end")) == 2
