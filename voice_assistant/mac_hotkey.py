"""
Mac Hotkey Module.

The Mac's keyboard shortcut which makes Nova listen, registered with Carbon's
RegisterEventHotKey, the Mac's twin of Windows' RegisterHotKey in tray.py. It needs no
Accessibility or Input Monitoring permission, sees the keys only when they're the shortcut,
and fails (eventHotKeyExistsErr) when macOS or another app already has them, which the
settings page then says. See docs/superpowers/specs/2026-11-26-mac-app-design.md.

Carbon is reached through ctypes only inside _Carbon, made on a Mac, and every call it makes
goes to the main thread through mac_main.on_main; everything else is plain Python, tested
anywhere with a fake in its place.
"""

import logging
import threading
from typing import Any, Callable, Optional, Tuple

from voice_assistant import mac_main

logger = logging.getLogger(__name__)

# Carbon's numbers for the modifiers a shortcut can hold (Events.h: controlKey, optionKey,
# shiftKey, cmdKey). "alt" is Option and "win" is Command, the keys in those places.
MODIFIER_FLAGS = {"ctrl": 0x1000, "alt": 0x0800, "shift": 0x0200, "win": 0x0100}

# What RegisterEventHotKey answers when the keys are already someone's (eventHotKeyExistsErr).
HOTKEY_EXISTS = -9878

# macOS's virtual key codes (Events.h, kVK_ANSI_* and kVK_F*) for shortcut.KEYS, which follow
# the keys' places on a US keyboard rather than any order. A Mac keyboard stops at F20, so
# F21 to F24 have none.
KEY_CODES = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9,
    "b": 11, "q": 12, "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "o": 31, "u": 32,
    "i": 34, "p": 35, "l": 37, "j": 38, "k": 40, "n": 45, "m": 46,
    "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23, "9": 25, "7": 26, "8": 28, "0": 29,
    "space": 49,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100,
    "f9": 101, "f10": 109, "f11": 103, "f12": 111, "f13": 105, "f14": 107, "f15": 113,
    "f16": 106, "f17": 64, "f18": 79, "f19": 80, "f20": 90,
}


def carbon_modifiers(modifiers: Tuple[str, ...]) -> int:
    """
    RegisterEventHotKey's modifier flags for a shortcut's modifiers.

    Raises:
        ValueError: For a modifier which isn't one of shortcut.MODIFIERS.
    """
    flags = 0
    for name in modifiers:
        if name not in MODIFIER_FLAGS:
            raise ValueError(f"no such modifier: {name!r}")
        flags |= MODIFIER_FLAGS[name]
    return flags


def key_code(key: str) -> Optional[int]:
    """
    macOS's virtual key code for one of shortcut.KEYS.

    Returns:
        The code, or None for a key a Mac keyboard hasn't got (F21 to F24) or which isn't
        one of them.
    """
    return KEY_CODES.get(key)


class Hotkey:
    """
    The one shortcut Nova holds on a Mac. A press of it calls on_press on the main thread,
    which must return quickly, as AppKit waits on it.

    Its lock is held while Carbon is asked, which waits on the main thread (up to
    mac_main.MAIN_WAIT), so a second register, unregister or close waits behind it; none of
    them may be called with the main thread itself waiting on that lock.
    """

    def __init__(self, on_press: Callable[[], None], carbon: Optional[Any] = None):
        """
        Args:
            on_press: Called for each press of the shortcut.
            carbon: Carbon's hotkey calls (install, register, unregister, remove); a real
                _Carbon when None, which only a Mac can make.

        Raises:
            OSError: When Carbon can't be loaded or its handler installed (not a Mac), or the
                main thread was too busy to install it (TimeoutError, an OSError).
        """
        self._on_press = on_press
        self._carbon = carbon if carbon is not None else _Carbon()
        self._lock = threading.Lock()
        # The registered shortcut's reference from Carbon, or None while there isn't one.
        self._ref = None
        self._carbon.install(self._pressed)

    def _pressed(self) -> None:
        try:
            self._on_press()
        except Exception:
            logger.exception("Couldn't pass on a press of Nova's shortcut")

    def register(self, modifiers: Tuple[str, ...], key: str) -> bool:
        """
        Registers the shortcut, letting go of the one before.

        Args:
            modifiers: Which of shortcut.MODIFIERS are held.
            key: One of shortcut.KEYS.

        Returns:
            True if it is registered; False if the Mac has no such key or macOS refused it,
            as when macOS or another app already has it.

        Raises:
            ValueError: For a modifier which isn't one of shortcut's.
            TimeoutError: When the main thread was too busy to be asked.
        """
        flags = carbon_modifiers(modifiers)
        with self._lock:
            # One at a time, and the old one goes even if the new one can't be had, so the
            # menu never shows a shortcut other than the one asked for.
            self._unregister()
            code = key_code(key)
            if code is None:
                logger.debug(f"A Mac has no key {key!r} for Nova's shortcut")
                return False
            status, ref = self._carbon.register(code, flags)
            if status != 0:
                taken = " (another app or macOS has it)" if status == HOTKEY_EXISTS else ""
                logger.debug(f"macOS refused Nova's shortcut, error {status}{taken}")
                return False
            self._ref = ref
            return True

    def unregister(self) -> None:
        """Lets the shortcut go, if one is registered."""
        with self._lock:
            self._unregister()

    def _unregister(self) -> None:
        if self._ref is not None:
            # Forgotten only once let go, so one which couldn't be is tried again next time.
            self._carbon.unregister(self._ref)
            self._ref = None

    def close(self) -> None:
        """Lets the shortcut go and stops listening for it, for good."""
        with self._lock:
            self._unregister()
            self._carbon.remove()


# Carbon's four-character codes, as the numbers it takes.
def _four(code: str) -> int:
    return int.from_bytes(code.encode("ascii"), "big")


class _Carbon:
    """Carbon's hotkey calls through ctypes, each made on the main thread."""

    PATH = "/System/Library/Frameworks/Carbon.framework/Carbon"
    # The event a hotkey's press is (CarbonEvents.h: kEventClassKeyboard, kEventHotKeyPressed).
    EVENT_CLASS = "keyb"
    EVENT_KIND = 5
    # Nova's hotkey id: its own signature, and the one shortcut it holds.
    SIGNATURE = "NOVA"
    HOTKEY_ID = 1

    def __init__(self):
        import ctypes

        c_void_p, c_uint32, c_int32 = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int32

        class EventTypeSpec(ctypes.Structure):
            _fields_ = [("eventClass", c_uint32), ("eventKind", c_uint32)]

        class EventHotKeyID(ctypes.Structure):
            _fields_ = [("signature", c_uint32), ("id", c_uint32)]

        self._ctypes = ctypes
        self._EventTypeSpec = EventTypeSpec
        self._EventHotKeyID = EventHotKeyID
        # EventHandlerUPP: OSStatus (*)(EventHandlerCallRef, EventRef, void *userData).
        self._Handler = ctypes.CFUNCTYPE(c_int32, c_void_p, c_void_p, c_void_p)
        lib = ctypes.CDLL(self.PATH)
        for name, argtypes, restype in (
            ("GetApplicationEventTarget", [], c_void_p),
            ("InstallEventHandler", [c_void_p, self._Handler, ctypes.c_ulong, ctypes.POINTER(EventTypeSpec),
                                     c_void_p, ctypes.POINTER(c_void_p)], c_int32),
            ("RemoveEventHandler", [c_void_p], c_int32),
            ("RegisterEventHotKey", [c_uint32, c_uint32, EventHotKeyID, c_void_p, c_uint32,
                                     ctypes.POINTER(c_void_p)], c_int32),
            ("UnregisterEventHotKey", [c_void_p], c_int32),
        ):
            function = getattr(lib, name)
            function.argtypes, function.restype = argtypes, restype
        self._lib = lib
        # The handler as Carbon calls it, kept for as long as this is, since Carbon holds
        # only a bare pointer to it; and the handler's reference, to remove it.
        self._callback = None
        self._handler = None
        # Every hotkey Carbon has registered and not yet let go, by address, so remove() can
        # let go of one whose register() was given up on after Carbon had made it.
        self._refs = {}

    def install(self, on_press: Callable[[], None]) -> None:
        """
        Has on_press called for each press of a hotkey this registers.

        Raises:
            OSError: When Carbon refused the handler.
        """
        ctypes = self._ctypes

        def pressed(call, event, data):
            on_press()
            return 0

        self._callback = self._Handler(pressed)

        def work():
            spec = self._EventTypeSpec(_four(self.EVENT_CLASS), self.EVENT_KIND)
            handler = ctypes.c_void_p()
            status = self._lib.InstallEventHandler(self._lib.GetApplicationEventTarget(), self._callback, 1,
                                                   ctypes.byref(spec), None, ctypes.byref(handler))
            if status != 0:
                raise OSError(f"InstallEventHandler failed, error {status}")
            self._handler = handler

        mac_main.on_main(work)

    def register(self, code: int, flags: int) -> Tuple[int, Any]:
        """
        Registers one hotkey.

        Returns:
            Carbon's answer (0 when registered) and the hotkey's reference.
        """
        ctypes = self._ctypes

        def work():
            ref = ctypes.c_void_p()
            hotkey_id = self._EventHotKeyID(_four(self.SIGNATURE), self.HOTKEY_ID)
            status = self._lib.RegisterEventHotKey(code, flags, hotkey_id, self._lib.GetApplicationEventTarget(),
                                                   0, ctypes.byref(ref))
            if status == 0:
                self._refs[ref.value] = ref
            return status, ref

        return mac_main.on_main(work)

    def unregister(self, ref: Any) -> None:
        """Lets one registered hotkey go."""
        def work():
            self._lib.UnregisterEventHotKey(ref)
            self._refs.pop(ref.value, None)

        mac_main.on_main(work)

    def remove(self) -> None:
        """Lets go of any hotkey still registered, and removes the handler install() put in."""
        handler, self._handler = self._handler, None

        def work():
            for ref in list(self._refs.values()):
                self._lib.UnregisterEventHotKey(ref)
            self._refs.clear()
            if handler is not None:
                self._lib.RemoveEventHandler(handler)

        mac_main.on_main(work)
