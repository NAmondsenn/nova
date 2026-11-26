"""
Mac App Module.

Nova's icon in the Mac's menu bar, its menu, and the keyboard shortcut which makes Nova
listen: the Mac's twin of tray.py's _Win32Tray, which tray.Tray drives in the same way, so
what the menu holds, which icon shows and when the shortcut is registered are worked out
there and in app_menu.py exactly as on Windows. See
docs/superpowers/specs/2026-11-26-mac-app-design.md.

AppKit only works on the main thread, which on a Mac runs AppKit's loop (mac_main.py), so
StatusItem hands every AppKit call there through mac_main.on_main, and a click or a press of
the shortcut, which AppKit and Carbon tell the main thread of, is only put on a queue for the
tray's thread to take. AppKit is imported only inside _AppKitStatus, made on a Mac, so this
module imports anywhere and is tested with fakes in its place and the hotkey's.
"""

import logging
import queue
import threading
from typing import Any, Callable, List, Optional, Tuple

from voice_assistant import mac_hotkey, mac_main
from voice_assistant.app_menu import Item

logger = logging.getLogger(__name__)

# AppKit's masks for the modifiers of a menu item's key equivalent (NSEventModifierFlags):
# Control, Option, Shift and Command. "alt" is Option and "win" is Command, the keys in
# those places.
MODIFIER_MASKS = {"ctrl": 1 << 18, "alt": 1 << 19, "shift": 1 << 17, "win": 1 << 20}

# The character AppKit gives F1 (NSF1FunctionKey); F2 to F20 follow it in order. A Mac
# keyboard stops at F20.
F1_CHARACTER = 0xF704
MAC_FUNCTION_KEYS = 20

# The size, in points, the icon is shown at in the menu bar. Its PNG is twice that in
# pixels, sharp on a Retina screen.
ICON_POINTS = 18

# The note which ends a wait without being an event.
_WAKE = object()

# A menu line as _AppKitStatus draws it: its title, its key equivalent and modifier mask
# (or None), whether it's ticked and whether it can be chosen; None for a separator.
Line = Optional[Tuple[str, Optional[Tuple[str, int]], bool, bool]]


def key_equivalent(modifiers: Tuple[str, ...], key: str) -> Optional[Tuple[str, int]]:
    """
    A menu item's key equivalent for a shortcut, which macOS draws beside the item in its
    own symbols ("⌃⌥N").

    Args:
        modifiers: Which of shortcut.MODIFIERS are held.
        key: One of shortcut.KEYS.

    Returns:
        The key's character (the lower-case letter or the digit, " " for the space bar, or
        AppKit's character for a function key) and the modifiers' mask; None for a key a Mac
        keyboard hasn't got (F21 to F24) or which isn't one of shortcut.KEYS.

    Raises:
        ValueError: For a modifier which isn't one of shortcut.MODIFIERS.
    """
    mask = 0
    for name in modifiers:
        if name not in MODIFIER_MASKS:
            raise ValueError(f"no such modifier: {name!r}")
        mask |= MODIFIER_MASKS[name]
    if len(key) == 1 and (key.isdigit() or "a" <= key <= "z"):
        return key, mask
    if key == "space":
        return " ", mask
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= MAC_FUNCTION_KEYS:
        return chr(F1_CHARACTER + int(key[1:]) - 1), mask
    return None


class StatusItem:
    """
    Nova's icon in the menu bar, as tray.Tray's backend: made, used and destroyed on the
    tray's own thread, all but wake, which any thread may call.

    If the shortcut's hotkey can't be made, that is logged once and the icon carries on
    without it: register then says the shortcut is refused.
    """

    def __init__(self, appkit: Optional[Any] = None, hotkey: Optional[Callable[..., Any]] = None):
        """
        Args:
            appkit: AppKit's side (start, show, menu and remove, each called on the main
                thread); a real _AppKitStatus when None, which only a Mac can start.
            hotkey: Makes the shortcut's hotkey, given what to call for a press (on the main
                thread); mac_hotkey.Hotkey when None.

        Raises:
            Exception: Whatever putting the icon in the menu bar raised, as TimeoutError
                when the main thread was too busy, or ImportError off a Mac.
        """
        self._appkit = appkit if appkit is not None else _AppKitStatus()
        self._events: "queue.Queue" = queue.Queue()
        # The registered shortcut's key equivalent, shown beside Listen, or None.
        self._equivalent: Optional[Tuple[str, int]] = None
        # Whether the icon was put in the menu bar, and whether this gave up waiting for it:
        # a start which finishes late then takes its icon away again.
        self._lock = threading.Lock()
        self._started = False
        self._given_up = False
        try:
            mac_main.on_main(self._start, wait=mac_main.MAIN_WAIT)
        except TimeoutError:
            with self._lock:
                self._given_up = True
                started = self._started
            if started:
                # It finished just as the wait ended, so the main thread takes it away again
                # once it can.
                mac_main.later(self._appkit.remove, "Couldn't take away an icon given up on")
            raise
        make_hotkey = hotkey if hotkey is not None else mac_hotkey.Hotkey
        try:
            self._hotkey = make_hotkey(self._pressed)
        except Exception as e:
            self._hotkey = None
            logger.warning(f"Couldn't listen for Nova's shortcut on this Mac, so it has none ({type(e).__name__})",
                           exc_info=True)

    def _start(self) -> None:
        """Puts the icon in the menu bar, on the main thread, unless it has been given up on by then."""
        self._appkit.start(self._clicked)
        with self._lock:
            if not self._given_up:
                self._started = True
                return
        self._appkit.remove()

    def _clicked(self) -> None:
        """A click on the icon, on the main thread: only noted, so AppKit isn't kept waiting."""
        self._events.put("click")

    def _pressed(self) -> None:
        """A press of the shortcut, on the main thread: only noted, as Carbon waits on it."""
        self._events.put("shortcut")

    def show(self, icon_path: str, hover: str) -> None:
        """
        Puts the icon in the menu bar, or changes it, with that text for when the pointer
        rests on it.

        Args:
            icon_path: The PNG, twice ICON_POINTS in pixels.
            hover: The text.

        Raises:
            TimeoutError: When the main thread was too busy to show it.
            OSError: When the PNG couldn't be read.
        """
        mac_main.on_main(lambda: self._appkit.show(icon_path, hover))

    def _lines(self, items: List[Item]) -> List[Line]:
        """The menu's lines as _AppKitStatus draws them, the shortcut beside the item with keys."""
        lines: List[Line] = []
        for item in items:
            if not item.id:
                lines.append(None)
                continue
            equivalent = self._equivalent if item.keys else None
            lines.append((item.label, equivalent, item.ticked, item.enabled))
        return lines

    def menu(self, items: List[Item]) -> Optional[str]:
        """
        Shows the menu under the icon until something is chosen or it is closed. The main
        thread is in it all that time, and the tray's thread waits for it.

        Args:
            items: Its lines, in order; one with no id is a separator.

        Returns:
            The id of the item chosen, or None if it was closed without one.
        """
        lines = self._lines(items)
        chosen = mac_main.on_main(lambda: self._appkit.menu(lines), wait=None)
        if chosen is None or not 0 <= chosen < len(items):
            return None
        return items[chosen].id or None

    def register(self, modifiers: Tuple[str, ...], key: str) -> bool:
        """
        Registers the shortcut, letting the old one go.

        Args:
            modifiers: Which of shortcut.MODIFIERS are held.
            key: One of shortcut.KEYS.

        Returns:
            True if it is registered; False if there's no hotkey, the Mac has no such key or
            macOS refused it, as when macOS or another app already has it.

        Raises:
            ValueError: For a modifier which isn't one of shortcut's.
            TimeoutError: When the main thread was too busy to be asked.
        """
        self._equivalent = None
        if self._hotkey is None:
            return False
        # Worked out first, so a modifier it refuses leaves no hotkey registered.
        equivalent = key_equivalent(modifiers, key)
        if not self._hotkey.register(modifiers, key):
            return False
        self._equivalent = equivalent
        return True

    def unregister(self) -> None:
        """Lets the shortcut go, if one is registered."""
        self._equivalent = None
        if self._hotkey is not None:
            self._hotkey.unregister()

    def wait(self, seconds: float) -> List[str]:
        """
        Waits until there's a click or a press, or wake is called, at most that long.

        Args:
            seconds: The most to wait.

        Returns:
            What happened, in order: "click" for each click on the icon and "shortcut" for
            each press of the shortcut.
        """
        noted = []
        try:
            noted.append(self._events.get(timeout=max(0.0, seconds)))
        except queue.Empty:
            return []
        while True:
            try:
                noted.append(self._events.get_nowait())
            except queue.Empty:
                break
        return [event for event in noted if event is not _WAKE]

    def wake(self) -> None:
        """Ends a wait at once, or the next one if none is under way. Safe from any thread."""
        self._events.put(_WAKE)

    def destroy(self) -> None:
        """Lets the shortcut go for good and takes the icon out of the menu bar, each even if the other fails."""
        self._equivalent = None
        hotkey, self._hotkey = self._hotkey, None
        if hotkey is not None:
            try:
                hotkey.close()
            except Exception:
                logger.debug("Couldn't let Nova's shortcut go", exc_info=True)
        mac_main.on_main(self._appkit.remove)


_target = None


def _target_class():
    """
    The class of the object AppKit sends the icon's clicks and the menu's choices to, made
    once: an Objective-C class can't be defined twice in one process.
    """
    global _target
    if _target is not None:
        return _target
    import Foundation

    class NovaStatusTarget(Foundation.NSObject):
        def clicked_(self, sender):
            try:
                self.on_click()
            except Exception:
                logger.exception("Couldn't pass on a click on Nova's icon")

        def chose_(self, sender):
            self.chosen = sender.tag()

    _target = NovaStatusTarget
    return _target


class _AppKitStatus:
    """
    The icon and its menu through AppKit. Every method is called on the main thread, by
    StatusItem through mac_main.on_main.
    """

    def __init__(self):
        self._item = None
        self._target = None
        # The images loaded, by their file, so each is read once.
        self._images = {}
        # Whether a menu said an item was chosen without its choice arriving, logged once.
        self._choice_lost = False

    def start(self, on_click: Callable[[], None]) -> None:
        """
        Puts an empty icon in the menu bar.

        Args:
            on_click: Called on the main thread for a click on it, left or right.
        """
        import AppKit

        item = AppKit.NSStatusBar.systemStatusBar().statusItemWithLength_(AppKit.NSSquareStatusItemLength)
        target = _target_class().alloc().init()
        target.on_click = on_click
        target.chosen = None
        button = item.button()
        button.setTarget_(target)
        button.setAction_("clicked:")
        # On the press, left or right, as the menu bar's own menus open.
        button.sendActionOn_(AppKit.NSEventMaskLeftMouseDown | AppKit.NSEventMaskRightMouseDown)
        # The button holds its target weakly, so this keeps it.
        self._item, self._target = item, target

    def show(self, icon_path: str, hover: str) -> None:
        """Sets the icon's picture, at ICON_POINTS square, and its hover text."""
        import AppKit

        image = self._images.get(icon_path)
        if image is None:
            image = AppKit.NSImage.alloc().initWithContentsOfFile_(icon_path)
            if image is None:
                raise OSError(f"couldn't read the icon {icon_path}")
            image.setSize_((ICON_POINTS, ICON_POINTS))
            self._images[icon_path] = image
        button = self._item.button()
        button.setImage_(image)
        button.setToolTip_(hover)

    def menu(self, lines: List[Line]) -> Optional[int]:
        """
        Pops the menu up under the icon, and returns once it's closed.

        Args:
            lines: The menu's lines, as StatusItem._lines makes them.

        Returns:
            The place in lines of the one chosen, or None.
        """
        import AppKit

        menu = AppKit.NSMenu.alloc().initWithTitle_("Nova")
        # Each item is enabled or greyed as the line says, not by AppKit's own checks.
        menu.setAutoenablesItems_(False)
        for number, line in enumerate(lines):
            if line is None:
                menu.addItem_(AppKit.NSMenuItem.separatorItem())
                continue
            title, equivalent, ticked, enabled = line
            key, mask = equivalent if equivalent is not None else ("", 0)
            entry = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, "chose:", key)
            if equivalent is not None:
                entry.setKeyEquivalentModifierMask_(mask)
            entry.setTarget_(self._target)
            entry.setTag_(number)
            entry.setEnabled_(enabled)
            entry.setState_(AppKit.NSControlStateValueOn if ticked else AppKit.NSControlStateValueOff)
            menu.addItem_(entry)
        self._target.chosen = None
        button = self._item.button()
        button.highlight_(True)
        try:
            # Just under the button, which is flipped, so its height is its bottom edge.
            picked = menu.popUpMenuPositioningItem_atLocation_inView_(
                None, (0, button.bounds().size.height + 5), button)
        finally:
            button.highlight_(False)
        chosen, self._target.chosen = self._target.chosen, None
        if picked and chosen is None and not self._choice_lost:
            # AppKit says an item was chosen but its action never came: taken as closed.
            logger.warning("Nova's menu said an item was chosen, but which never arrived")
            self._choice_lost = True
        return chosen

    def remove(self) -> None:
        """Takes the icon out of the menu bar, if it's there."""
        import AppKit

        if self._item is not None:
            AppKit.NSStatusBar.systemStatusBar().removeStatusItem_(self._item)
            self._item = None
