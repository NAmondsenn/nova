"""
Mac Main Module.

How the satellite shares a Mac with AppKit. AppKit only works on the process's main thread,
and its loop must keep turning there for the menu-bar icon, the orb, the shortcut and Touch
ID, so on a Mac the main thread runs AppKit's loop and the satellite runs on a thread of its
own (on Windows the satellite has the main thread, and the tray and the orb have threads of
theirs). See docs/superpowers/specs/2026-11-26-mac-app-design.md.

on_main() hands AppKit work to the main thread and waits for it, but never for good unless
asked to, so nothing the satellite does hangs while the main thread is busy (the menu held
open, a Touch ID prompt up). AppKit is imported only inside the functions which need it, on
a Mac, so this module imports anywhere and is tested with fakes in place of the posting and
the loop.
"""

import logging
import os
import signal
import threading
from typing import Any, Callable, Optional, TypeVar

logger = logging.getLogger(__name__)

# The most seconds work handed to the main thread is waited for before it's given up on.
MAIN_WAIT = 5

# How often, in seconds, the main thread looks whether the satellite has finished. Python
# only runs a signal's handler once Python code runs on the main thread, so this also bounds
# how long a SIGTERM waits while AppKit's loop has nothing else to do.
TICK = 0.25

T = TypeVar("T")


def _is_main() -> bool:
    """Whether this is the main thread, which AppKit's loop runs on."""
    return threading.current_thread() is threading.main_thread()


def _post(work: Callable[[], None]) -> None:
    """
    Has the main thread's loop call work once it next can, and returns at once.

    callAfter posts in the run loop's common modes, so the work runs even while a menu is
    being tracked.
    """
    from PyObjCTools import AppHelper

    AppHelper.callAfter(work)


def on_main(work: Callable[[], T], wait: Optional[float] = MAIN_WAIT) -> T:
    """
    Runs work on the main thread and gives back what it returns.

    Args:
        work: What to run; anything AppKit or Carbon is asked must be.
        wait: The most seconds to wait for it, or None to wait for good (the menu only, which
            holds the main thread for as long as it's open).

    Returns:
        What work returned.

    Raises:
        TimeoutError: When the main thread hasn't finished it within wait. If it hadn't
            started, it's dropped and never runs; if it had, its result is thrown away.
        Exception: Whatever work raised.
    """
    if _is_main():
        return work()
    done = threading.Event()
    lock = threading.Lock()
    state = {"given_up": False}

    def task():
        with lock:
            if state["given_up"]:
                return
            state["started"] = True
        try:
            state["result"] = work()
        except BaseException as e:  # noqa: BLE001 - handed back to the caller to raise
            state["error"] = e
        finally:
            done.set()

    _post(task)
    if not done.wait(wait):
        with lock:
            state["given_up"] = True
        raise TimeoutError(f"the main thread didn't finish the work within {wait} seconds")
    if "error" in state:
        raise state["error"]
    return state["result"]


class _AppKitLoop:
    """
    AppKit's loop on the main thread: an app with no Dock icon and no menu bar of its own (the
    accessory policy), a timer calling tick, and a delegate passing on a reopen.
    """

    def __init__(self):
        self._app = None

    def start(self, tick: Callable[[], None], reopen: Callable[[], None]) -> None:
        """
        Runs AppKit's loop until stop() is called.

        Args:
            tick: Called every TICK seconds, even while a menu is open.
            reopen: Called when the app is opened again while running (from Finder,
                Spotlight or the Dock).
        """
        import AppKit
        import Foundation

        app = AppKit.NSApplication.sharedApplication()
        app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
        delegate = _delegate_class().alloc().init()
        delegate.calls = (tick, reopen)
        # The app holds its delegate weakly, so this keeps it.
        self._delegate = delegate
        app.setDelegate_(delegate)
        timer = Foundation.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(
            TICK, delegate, "tick:", None, True)
        # The common modes, so it keeps firing while a menu is tracked.
        Foundation.NSRunLoop.currentRunLoop().addTimer_forMode_(timer, Foundation.NSRunLoopCommonModes)
        self._app = app
        try:
            app.run()
        finally:
            timer.invalidate()

    def stop(self) -> None:
        """Ends start()'s loop. Only called on the main thread, from tick."""
        import AppKit

        app = self._app
        if app is None:
            return
        app.stop_(None)
        # stop: takes effect only once the loop has handled an event, so one is posted.
        event = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            AppKit.NSEventTypeApplicationDefined, (0, 0), 0, 0, 0, None, 0, 0, 0)
        app.postEvent_atStart_(event, True)


_delegate = None


def _delegate_class():
    """
    The app delegate's class, made once: an Objective-C class can't be defined twice in one
    process.
    """
    global _delegate
    if _delegate is not None:
        return _delegate
    import AppKit
    import Foundation

    class NovaAppDelegate(Foundation.NSObject):
        def tick_(self, timer):
            _call_safely(self.calls[0], "Couldn't look at the satellite")

        def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visible):
            _call_safely(self.calls[1], "Couldn't pass on Nova being opened again")
            return False

        def applicationShouldTerminate_(self, app):
            # Logging out, or a Quit from the system, asks the app to end: it's taken the
            # way launchd's stop is, so the satellite stops cleanly first, and the process
            # then exits once run() returns.
            os.kill(os.getpid(), signal.SIGTERM)
            return AppKit.NSTerminateLater

    _delegate = NovaAppDelegate
    return _delegate


def _call_safely(call: Callable[[], None], failed: str) -> None:
    """Calls call, logging anything it raises: an exception mustn't escape into AppKit."""
    try:
        call()
    except Exception:
        logger.exception(failed)


def run(make: Callable[[], Any], on_reopen: Callable[[Any], None] = lambda made: None,
        loop: Optional[Any] = None) -> int:
    """
    Makes and runs the satellite on a thread of its own while the main thread runs AppKit's
    loop, until the satellite has finished. Called on the main thread.

    SIGINT and SIGTERM (Ctrl+C, launchd stopping the LaunchAgent, logging out) have the
    satellite stop as its Quit does; the handlers from before are put back afterwards.

    Args:
        make: Makes the satellite, on its thread, as Satellite(Config()) does.
        on_reopen: Given the satellite when the app is opened again while it's running; not
            called before the satellite is made.
        loop: The main thread's loop (start(tick, reopen) and stop()); AppKit's when None.

    Returns:
        What the process exits with: the code the satellite exited with (0 for none), or 1
        when it couldn't be made or ended in an error.
    """
    loop = loop if loop is not None else _AppKitLoop()
    lock = threading.Lock()
    state = {"made": None, "stopping": False, "code": 1}

    def satellite():
        try:
            made = make()
            with lock:
                state["made"] = made
                stopping = state["stopping"]
            if stopping:
                made.stop(0)
            made.run()
            state["code"] = 0
        except SystemExit as e:
            state["code"] = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
        except BaseException:
            logger.exception("The satellite stopped with an error")
            state["code"] = 1

    def stop(number, frame):
        with lock:
            state["stopping"] = True
            made = state["made"]
        logger.info(f"Signal {number}: stopping the satellite")
        if made is not None:
            made.stop(0)

    def tick():
        if not thread.is_alive():
            loop.stop()

    def reopen():
        made = state["made"]
        if made is not None:
            on_reopen(made)

    before = {number: signal.getsignal(number) for number in (signal.SIGINT, signal.SIGTERM)}
    for number in before:
        signal.signal(number, stop)
    thread = threading.Thread(target=satellite, daemon=True, name="satellite")
    try:
        thread.start()
        loop.start(tick, reopen)
        thread.join()
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
    return state["code"]
