"""
Mac Orb Module.

Nova's orb on the Mac's screen: the window screen_orb.ScreenOrb draws in on a Mac, as
_Win32Window is on Windows, so when the orb shows, where it sits, how it fades and what it
looks like are worked out there and in orb_drawing.py exactly as on the PC. See
docs/superpowers/specs/2026-11-26-mac-app-design.md.

The window floats above everything, on every Space and over full-screen apps, lets every
click through to what is under it and never takes the keyboard. AppKit only works on the
main thread, which on a Mac runs AppKit's loop (mac_main.py), so OrbWindow hands each call
there through mac_main.on_main, and a frame the main thread doesn't take within PUT_WAIT is
given up on: ScreenOrb drops that showing and tries afresh at the next. AppKit and Quartz are
imported only inside _AppKitOrb, made on a Mac, so this module imports anywhere and is tested
with a fake in its place.
"""

import logging
from typing import Any, Optional, Tuple

import numpy as np

from voice_assistant import mac_main

logger = logging.getLogger(__name__)

# The most seconds a frame, a hide or a look at the screen waits for the main thread. A frame
# is due every thirtieth of a second, so one which waits this long is already stale, and the
# main thread is held (a menu open, a Touch ID prompt up).
PUT_WAIT = 1.0

# The window's level: NSStatusWindowLevel, above ordinary windows, floating panels and the
# Dock, as the PC's orb is topmost.
LEVEL = 25

# How a frame's bytes are read (CGBitmapInfo): the alpha first and the colours already
# multiplied by it (kCGImageAlphaPremultipliedFirst, 2), in 32-bit little-endian words
# (kCGBitmapByteOrder32Little, 0x2000). In memory that is blue, green, red and alpha, the
# order orb_drawing makes frames in for Windows.
BITMAP_INFO = 0x2002

# The window's collection behaviour (NSWindowCollectionBehavior): on every Space
# (CanJoinAllSpaces, 1 << 0), not moved by Mission Control (Stationary, 1 << 4), left out of
# Cmd+` (IgnoresCycle, 1 << 6), and shown over an app in full screen (FullScreenAuxiliary,
# 1 << 8).
COLLECTION = (1 << 0) | (1 << 4) | (1 << 6) | (1 << 8)

Rect = Tuple[float, float, float, float]


def work_area_pixels(frame: Rect, visible: Rect, scale: float) -> Tuple[int, int, int, int]:
    """
    The menu-bar screen less the menu bar and the Dock, as ScreenOrb places the orb in it.

    AppKit counts in points from the bottom-left corner of the menu-bar screen, upwards;
    ScreenOrb, as Windows does, counts in pixels from the top-left, downwards.

    Args:
        frame: The menu-bar screen's frame, as (x, y, width, height) in points.
        visible: Its visibleFrame, clear of the menu bar and the Dock, the same way.
        scale: Its backingScaleFactor, pixels to a point.

    Returns:
        The visible part as (left, top, right, bottom) in pixels.
    """
    top_edge = frame[1] + frame[3]
    x, y, width, height = visible
    return (round(x * scale), round((top_edge - (y + height)) * scale),
            round((x + width) * scale), round((top_edge - y) * scale))


def window_rect(screen_height: float, scale: float, x: int, y: int, side: int) -> Rect:
    """
    The window's AppKit frame for a frame put with its top-left corner at a pixel: the
    reverse of work_area_pixels.

    Args:
        screen_height: The top edge of the menu-bar screen, in points from its bottom.
        scale: Its backingScaleFactor.
        x: Where the frame's left edge goes, in pixels from the left.
        y: Where its top edge goes, in pixels from the top.
        side: Its width and height in pixels.

    Returns:
        The window's frame as (x, y, width, height) in points from the bottom-left.
    """
    points = side / scale
    return x / scale, screen_height - y / scale - points, points, points


class OrbWindow:
    """
    The orb's window on a Mac, the backend ScreenOrb uses there. Called on ScreenOrb's own
    thread; every AppKit call is handed to the main thread.

    Making it raises whatever AppKit raised (TimeoutError if the main thread didn't make it
    in time), and so do work_area, dpi_scale, put and hide.
    """

    def __init__(self, appkit: Optional[Any] = None):
        """
        Args:
            appkit: AppKit's side (make, screen, put, hide and close, each called on the
                main thread); _AppKitOrb when left out. Tests give a fake.
        """
        self._appkit = appkit if appkit is not None else _AppKitOrb()
        mac_main.on_main(self._appkit.make)

    def _screen(self) -> Tuple[Rect, Rect, float]:
        """The menu-bar screen's frame, visibleFrame and scale."""
        return mac_main.on_main(self._appkit.screen, wait=PUT_WAIT)

    def work_area(self) -> Tuple[int, int, int, int]:
        """The menu-bar screen less the menu bar and the Dock, as (left, top, right, bottom) in pixels."""
        return work_area_pixels(*self._screen())

    def dpi_scale(self) -> float:
        """The menu-bar screen's pixels to a point: 2.0 on a Retina screen."""
        return self._screen()[2]

    def put(self, frame: np.ndarray, x: int, y: int) -> None:
        """
        Shows a frame with its top-left corner there, on top of everything, without taking
        the keyboard.

        Args:
            frame: A square (side, side, 4) array of uint8: blue, green, red and alpha, the
                colours already multiplied by the alpha.
            x: Where its left edge goes, in the screen's pixels.
            y: Where its top edge goes.

        Raises:
            ValueError: The frame isn't square, as window_rect takes one side.
            TimeoutError: The main thread didn't take it within PUT_WAIT.
        """
        pixels = np.ascontiguousarray(frame, dtype=np.uint8)
        height, width = pixels.shape[0], pixels.shape[1]
        if pixels.shape != (width, width, 4):
            raise ValueError(f"a frame should be square, (side, side, 4), not {frame.shape}")
        data = pixels.tobytes()

        def work():
            # The screen is looked at afresh for every frame, in the same trip to the main
            # thread, so the orb follows a screen which changes (a display plugged in, the
            # resolution changed) by the next frame. NSScreen.screens is cheap enough to ask
            # thirty times a second.
            screen, _, scale = self._appkit.screen()
            rect = window_rect(screen[1] + screen[3], scale, x, y, width)
            self._appkit.put(data, width, height, BITMAP_INFO, rect)

        mac_main.on_main(work, wait=PUT_WAIT)

    def hide(self) -> None:
        """Takes the window off the screen."""
        mac_main.on_main(self._appkit.hide, wait=PUT_WAIT)

    def pump(self) -> None:
        """Nothing: AppKit's loop on the main thread hands the window its events."""

    def destroy(self) -> None:
        """
        Closes the window, waiting at most PUT_WAIT, so the satellite's Quit isn't held by a
        busy main thread.

        Raises:
            TimeoutError: The main thread didn't take it within PUT_WAIT.
        """
        mac_main.on_main(self._appkit.close, wait=PUT_WAIT)


_window_cls = None


def _window_class():
    """
    The window's class, made once: an Objective-C class can't be defined twice in one
    process. A borderless window already refuses to be key or main; this says so outright,
    so the orb can never take the keyboard or the focus from the app in front.
    """
    global _window_cls
    if _window_cls is not None:
        return _window_cls
    import AppKit

    class NovaOrbWindow(AppKit.NSWindow):
        def canBecomeKeyWindow(self):
            return False

        def canBecomeMainWindow(self):
            return False

    _window_cls = NovaOrbWindow
    return _window_cls


class _AppKitOrb:
    """
    The window itself, through AppKit and Quartz: borderless, see-through and shadowless,
    above everything and click-through. Each frame becomes a CGImage set as the contents of
    a layer of the orb's own, which the content view hosts. Only ever called on the main thread, by OrbWindow through
    mac_main.on_main.
    """

    def __init__(self):
        self._window = None
        self._layer = None
        self._shown = False
        self._space = None
        # macOS's hold against App Nap while the orb shows (see _awake), or None.
        self._activity = None

    def _awake(self, awake: bool) -> None:
        """
        Holds App Nap off while the orb shows, and lets it back once it's down. Nova lives in
        the menu bar, which macOS counts as out of sight, so it may nap Nova and stretch the
        waits between frames; the orb's frames are a user's to see, and latency-critical.
        """
        import Foundation

        info = Foundation.NSProcessInfo.processInfo()
        if awake and self._activity is None:
            self._activity = info.beginActivityWithOptions_reason_(
                Foundation.NSActivityUserInitiatedAllowingIdleSystemSleep | Foundation.NSActivityLatencyCritical,
                "Nova's orb is showing")
        elif not awake and self._activity is not None:
            info.endActivity_(self._activity)
            self._activity = None

    def make(self) -> None:
        """Makes the window, off the screen."""
        import AppKit
        import Quartz

        window = _window_class().alloc().initWithContentRect_styleMask_backing_defer_(
            ((0.0, 0.0), (1.0, 1.0)), AppKit.NSWindowStyleMaskBorderless, AppKit.NSBackingStoreBuffered, False)
        window.setReleasedWhenClosed_(False)
        window.setOpaque_(False)
        window.setBackgroundColor_(AppKit.NSColor.clearColor())
        window.setHasShadow_(False)
        window.setIgnoresMouseEvents_(True)
        window.setLevel_(LEVEL)
        window.setCollectionBehavior_(COLLECTION)
        # Left up when another app is in front or Nova's own app is hidden.
        window.setHidesOnDeactivate_(False)
        window.setCanHide_(False)
        # Layer-hosting: the view is given a layer of the orb's own before it's told to want
        # one, so AppKit never draws into it and its contents are only ever the orb's frames.
        layer = Quartz.CALayer.layer()
        view = window.contentView()
        view.setLayer_(layer)
        view.setWantsLayer_(True)
        self._layer = layer
        self._space = Quartz.CGColorSpaceCreateWithName(Quartz.kCGColorSpaceSRGB)
        self._window = window

    def screen(self) -> Tuple[Rect, Rect, float]:
        """
        The menu-bar screen's frame and visibleFrame in points, and its backingScaleFactor.

        Raises:
            OSError: There's no screen, as with the lid shut and no display attached.
        """
        import AppKit

        screens = AppKit.NSScreen.screens()
        if not screens:
            raise OSError("the Mac has no screen")
        # The first screen is the one with the menu bar, whose bottom-left is AppKit's (0, 0);
        # mainScreen is whichever has the window in front, which can change under the orb.
        screen = screens[0]
        frame, visible = screen.frame(), screen.visibleFrame()
        return ((frame.origin.x, frame.origin.y, frame.size.width, frame.size.height),
                (visible.origin.x, visible.origin.y, visible.size.width, visible.size.height),
                float(screen.backingScaleFactor()))

    def put(self, data: bytes, width: int, height: int, bitmap_info: int, rect: Rect) -> None:
        """
        Shows the frame in the window, moved to rect, and brings it up if it was down.

        Raises:
            OSError: Quartz couldn't make an image of the frame.
        """
        import Foundation
        import Quartz

        provider = Quartz.CGDataProviderCreateWithCFData(Foundation.NSData.dataWithBytes_length_(data, len(data)))
        image = Quartz.CGImageCreate(width, height, 8, 32, width * 4, self._space, bitmap_info, provider, None,
                                     False, Quartz.kCGRenderingIntentDefault)
        if image is None:
            raise OSError("Quartz couldn't make an image of the orb's frame")
        # Moved first, so a frame of a new size is never drawn stretched to the old one.
        x, y, w, h = rect
        self._window.setFrame_display_(((x, y), (w, h)), True)
        # Without animation, or Core Animation would fade between frames on its own.
        Quartz.CATransaction.begin()
        Quartz.CATransaction.setDisableActions_(True)
        try:
            self._layer.setContents_(image)
        finally:
            Quartz.CATransaction.commit()
        if not self._shown:
            # Shown only once its frame is in, so it never flashes what it last showed, and
            # put back in front each time: orderFrontRegardless shows it without making
            # Nova the active app, so the app in front keeps the keyboard.
            self._window.orderFrontRegardless()
            self._shown = True
            self._awake(True)

    def hide(self) -> None:
        """Takes the window off the screen."""
        if self._shown:
            self._window.orderOut_(None)
            self._shown = False
            self._awake(False)

    def close(self) -> None:
        """Closes the window, as far as it was made."""
        if self._window is not None:
            self._window.orderOut_(None)
            self._window.close()
            self._window = None
            self._shown = False
        self._awake(False)
