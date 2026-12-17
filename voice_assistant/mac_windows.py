"""
Mac Windows Module.

The Mac satellite's open apps: which have a window open, quitting or hiding an app,
closing the window in front, and opening something and bringing it to the front - the
same functions as pc_windows, which the satellite calls by these names. See
docs/superpowers/specs/2026-11-26-mac-app-design.md.

An app is closed only as its own Quit closes it (NSRunningApplication.terminate), so it can
ask about unsaved work: nothing is ever killed. "Close this" closes only the front window,
by pressing its close button through the Accessibility API, which macOS lets Nova do only
once it's allowed in Privacy & Security; until then it raises PermissionError, so the
satellite can say why. Nova's own process and Finder (the desktop, and always running) are
never closed or hidden, and never count as open or in front.

The Mac itself is reached through _Cocoa, made by load() only on a Mac; tests give this
module a fake of it instead, so it imports anywhere and the tests run on the Pi.
"""

import logging
import os
import subprocess
import sys
import time
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Set, Tuple

from voice_assistant import mac_identity, pc_windows
from voice_assistant.computers import plain

logger = logging.getLogger(__name__)

# Finder's bundle id: the desktop is Finder's, and Finder is never quit or hidden.
FINDER = "com.apple.finder"

# Nova's own bundle id, as mac_apps has it: never closed, even when it's run some other way.
OWN_BUNDLE = mac_identity.id_in_use()

# How long something just opened has to show a window to be brought to the front, and
# how often it's looked for meanwhile, in seconds - as on the PC.
FRONT_WAIT = pc_windows.FRONT_WAIT
FRONT_EVERY = pc_windows.FRONT_EVERY

# How long a browser which was already open has to open a window of its own, before its
# open one is taken to have the new tab, in seconds - as on the PC.
BROWSER_SETTLE = pc_windows.BROWSER_SETTLE

# The most seconds `open` is waited for. It returns once Launch Services has the app
# starting, well within this; one which hangs is an OSError rather than a stuck reply.
OPEN_WAIT = 3.0

# The smallest window, in points each way, which counts as one a person has open.
MIN_WINDOW = 50

# How long a hide is given to show, and how often it's looked for: macOS hides an app a
# moment after it's asked, and its hide() answers NO even when it does (macOS 27).
HIDE_WAIT = 1.0
HIDE_EVERY = 0.05

# The Mac's own calls, once load() has made them - None until then, and off a Mac.
_api = None


def load() -> bool:
    """
    Makes the Mac's calls, on a Mac.

    Returns:
        Whether they could be - never on another system, nor where it fails, which is logged.
    """
    global _api
    if _api is not None:
        return True
    if sys.platform != "darwin":
        return False
    try:
        _api = _Cocoa()
    except Exception as e:
        logger.warning(f"Couldn't reach the Mac's apps, so this Mac opens and closes nothing ({type(e).__name__})")
        return False
    return True


def set_installed(items: List[Dict]):
    """
    Does nothing: on the PC this names a game's window as the list of things to open does,
    but a Mac's games are apps, named as their .app already.

    Args:
        items: The list, from mac_apps - unused.
    """


class _App(NamedTuple):
    """A running app as this module names it."""
    # Its .app's name, as mac_apps names it in the list of things to open - else its own.
    name: str
    # Its own name, as its menu bar shows it ("Code" for Visual Studio Code).
    own: str
    bundle: str
    hidden: bool


def _apps(finder: bool = False) -> Dict[int, _App]:
    """
    The regular running apps which may be listed and closed, by pid: never Nova, nor
    Finder, nor one with no name. macOS keeps this list up to date through the main
    thread's run loop, so while that's busy (the menu held open) it can be a moment stale.

    Args:
        finder: Whether Finder is among them, for hiding it by name: that hides only its windows.

    Returns:
        {pid: _App}.
    """
    own_pid = _api.own_pid()
    found = {}
    for pid, own, bundle, file_name, hidden in _api.apps():
        own, file_name, bundle = (own or "").strip(), (file_name or "").strip(), bundle or ""
        name = file_name or own
        if not pid or pid == own_pid or not name or bundle == OWN_BUNDLE or (bundle == FINDER and not finder):
            continue
        found[pid] = _App(name, own or name, bundle, bool(hidden))
    return found


def _matches(wanted: str, app: _App) -> bool:
    """
    Whether a name asked for is an app's: its .app's name ("Visual Studio Code"), its own
    ("Code"), or the last part of its bundle id ("vscode").
    """
    return bool(wanted) and wanted in (plain(app.name), plain(app.own), plain(app.bundle.rsplit(".", 1)[-1]))


def _front() -> Optional[Tuple[int, str]]:
    """The app in front, as (pid, name) - or None for nothing, Nova, Finder or an app which isn't regular."""
    pid = _api.front()
    if not pid:
        return None
    app = _apps().get(pid)
    return (pid, app.name) if app is not None else None


def open_windows() -> List[str]:
    """
    The names of the apps with a window open, each once, in order of name: one minimised,
    on another Space or full screen counts, and so does a hidden app, as on the PC a
    minimised window does - so it can still be closed or hidden by name.
    """
    windowed = _api.with_windows()
    return sorted({app.name for pid, app in _apps().items() if pid in windowed or app.hidden}, key=str.lower)


def close(name: str) -> Optional[str]:
    """
    Quits an app, as its own Quit would, so it can ask about unsaved work.

    Args:
        name: The app, as open_windows names it - or its own name, or the last part of its bundle id.

    Returns:
        The app's name, or None if it isn't running.
    """
    wanted, closed = plain(name), None
    for pid, app in _apps().items():
        if _matches(wanted, app) and _api.terminate(pid):
            closed = app.name
    return closed


def close_front() -> Optional[str]:
    """
    Closes the front app's front window, as its close button would - the app keeps running.

    Returns:
        Its app's name, or None if what's in front is nothing, Nova, Finder's desktop, or a
        window which wouldn't close.

    Raises:
        PermissionError: Nova isn't allowed the Accessibility API, which macOS has been asked for.
    """
    front = _front()
    if front is None or not _api.close_front_window(front[0]):
        return None
    return front[1]


def hide(name: str) -> Optional[str]:
    """
    Hides an app, as its Hide would: nothing is closed. One already hidden still counts, so
    asking twice answers the same. Finder can be hidden by name, though never closed.

    Args:
        name: The app, as open_windows names it - or its own name, or the last part of its bundle id.

    Returns:
        The app's name, or None if it isn't running.
    """
    wanted, hidden = plain(name), None
    for pid, app in _apps(finder=True).items():
        if _matches(wanted, app) and _api.hide(pid):
            hidden = app.name
    return hidden


def hide_front() -> Optional[str]:
    """
    Hides the app in front, as its Hide would.

    Returns:
        Its name, or None if what's in front is nothing, Nova or Finder's desktop.
    """
    front = _front()
    if front is None or not _api.hide(front[0]):
        return None
    return front[1]


def ready_to_open() -> FrozenSet[int]:
    """
    Gets ready to open something: notes the apps running now, Nova and Finder among them,
    for bring_to_front to tell which is new. Unlike the PC's, it has no foreground lock to
    lift. Never raises.

    Returns:
        The pids of the regular apps running now, or none if they can't be listed.
    """
    try:
        return frozenset(app[0] for app in _api.apps())
    except Exception as e:
        logger.warning(f"Couldn't list the apps before opening something ({type(e).__name__})")
        return frozenset()


def start(target: str):
    """
    Opens something - an app's bundle id from mac_apps, or a web address in the default browser.

    Raises:
        OSError: The Mac couldn't open it.
    """
    if target[:8].lower() == "https://":
        _api.open_url(target)
    else:
        _api.open_bundle(target)


def bring_to_front(before: FrozenSet[int], browser: bool = False, wait: float = FRONT_WAIT) -> bool:
    """
    Brings what was just opened to the front: `open` usually does, but an app launched from
    a background process can come up behind the one in front. Best effort, and never
    raises: a failure is logged by its type.

    Args:
        before: The apps running before it was opened, from ready_to_open.
        browser: Whether a web address was opened - when the default browser, if it was
            already open, has the new tab in its open window, so it's brought forward.
        wait: The most seconds to look for it.

    Returns:
        Whether an app was brought to the front.
    """
    try:
        started = time.monotonic()
        browser_id = _api.default_browser() if browser else None
        while True:
            apps = _apps()
            windowed = _api.with_windows()
            target = next((pid for pid in apps if pid not in before and pid in windowed), None)
            if target is None and browser_id and time.monotonic() - started >= BROWSER_SETTLE:
                target = next((pid for pid, app in apps.items() if app.bundle == browser_id), None)
            if target is not None:
                if _api.activate(target):
                    return True
                logger.info("The Mac wouldn't let what was opened come to the front")
                return False
            if time.monotonic() - started >= wait:
                logger.info("Nothing which was opened showed a window to bring to the front")
                return False
            time.sleep(FRONT_EVERY)
    except Exception as e:
        logger.warning(f"Couldn't bring what was opened to the front ({type(e).__name__})")
        return False


class _Cocoa:
    """The few Mac calls this module uses, through PyObjC and `open` - made only on a Mac."""

    def __init__(self):
        import AppKit
        import ApplicationServices
        import Quartz

        self._appkit = AppKit
        self._ax = ApplicationServices
        self._quartz = Quartz
        self._workspace = AppKit.NSWorkspace.sharedWorkspace()
        # Whether macOS has asked him to allow the Accessibility API yet: once is enough.
        self._asked = False

    def _app(self, pid: int):
        return self._appkit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)

    def apps(self) -> List[Tuple[int, str, str, str, bool]]:
        """The running apps with a Dock icon, as (pid, own name, bundle id, .app name, hidden)."""
        regular = self._appkit.NSApplicationActivationPolicyRegular
        found = []
        for app in self._workspace.runningApplications():
            if app.activationPolicy() != regular:
                continue
            url = app.bundleURL()
            file_name = str(url.lastPathComponent() or "") if url is not None else ""
            if file_name.endswith(".app"):
                file_name = file_name[:-len(".app")]
            found.append((int(app.processIdentifier()), str(app.localizedName() or ""),
                          str(app.bundleIdentifier() or ""), file_name, bool(app.isHidden())))
        return found

    def with_windows(self) -> Set[int]:
        """
        The pids owning a window at the normal level - not a menu, the Dock or the desktop -
        on screen or not, so one minimised, on another Space or full screen counts. Windows
        smaller than MIN_WINDOW each way are left out: apps keep tiny or empty ones unseen.
        """
        quartz = self._quartz
        listed = quartz.CGWindowListCopyWindowInfo(
            quartz.kCGWindowListOptionAll | quartz.kCGWindowListExcludeDesktopElements, quartz.kCGNullWindowID)
        found = set()
        for window in listed or []:
            pid, bounds = window.get(quartz.kCGWindowOwnerPID), window.get(quartz.kCGWindowBounds) or {}
            if (pid and window.get(quartz.kCGWindowLayer) == 0 and bounds.get("Width", 0) >= MIN_WINDOW
                    and bounds.get("Height", 0) >= MIN_WINDOW):
                found.add(int(pid))
        return found

    def front(self) -> Optional[int]:
        app = self._workspace.frontmostApplication()
        return int(app.processIdentifier()) if app is not None else None

    @staticmethod
    def own_pid() -> int:
        return os.getpid()

    def terminate(self, pid: int) -> bool:
        app = self._app(pid)
        return bool(app is not None and app.terminate())

    def hide(self, pid: int) -> bool:
        """Whether the app is hidden once asked: one already hidden counts, and what hide() answers doesn't."""
        app = self._app(pid)
        if app is None:
            return False
        if app.isHidden():
            return True
        app.hide()
        deadline = time.monotonic() + HIDE_WAIT
        while True:
            if app.isHidden():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(HIDE_EVERY)

    def activate(self, pid: int) -> bool:
        app = self._app(pid)
        return bool(app is not None and app.activateWithOptions_(self._appkit.NSApplicationActivateIgnoringOtherApps))

    def close_front_window(self, pid: int) -> bool:
        """
        Presses the close button of an app's focused window through the Accessibility API.

        Raises:
            PermissionError: Nova isn't trusted to use it - macOS is asked to offer it, once.
        """
        ax = self._ax
        if not ax.AXIsProcessTrusted():
            if not self._asked:
                self._asked = True
                ax.AXIsProcessTrustedWithOptions({ax.kAXTrustedCheckOptionPrompt: True})
            raise PermissionError("Nova isn't allowed to use the Accessibility API")
        app = ax.AXUIElementCreateApplication(pid)
        error, window = ax.AXUIElementCopyAttributeValue(app, ax.kAXFocusedWindowAttribute, None)
        if error or window is None:
            return False
        error, button = ax.AXUIElementCopyAttributeValue(window, ax.kAXCloseButtonAttribute, None)
        if error or button is None:
            return False
        return ax.AXUIElementPerformAction(button, ax.kAXPressAction) == 0

    @staticmethod
    def _open(arguments: List[str]):
        try:
            subprocess.run(["open", *arguments], capture_output=True, check=True, timeout=OPEN_WAIT)
        except subprocess.SubprocessError as e:
            raise OSError(f"open failed ({type(e).__name__})") from e

    def open_bundle(self, bundle_id: str):
        self._open(["-b", bundle_id])

    def open_url(self, url: str):
        self._open([url])

    def default_browser(self) -> Optional[str]:
        """The bundle id of the app which opens https addresses, or None."""
        url = self._workspace.URLForApplicationToOpenURL_(self._appkit.NSURL.URLWithString_("https://example.com"))
        if url is None:
            return None
        bundle = self._appkit.NSBundle.bundleWithURL_(url)
        identifier = bundle.bundleIdentifier() if bundle is not None else None
        return str(identifier) if identifier else None
