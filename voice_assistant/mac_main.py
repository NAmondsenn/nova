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
import time
from typing import Any, Callable, Optional, TypeVar

logger = logging.getLogger(__name__)

# The most seconds work handed to the main thread is waited for before it's given up on.
MAIN_WAIT = 5

# How often, in seconds, the main thread looks whether the satellite has finished. Python
# only runs a signal's handler once Python code runs on the main thread, so this also bounds
# how long a SIGTERM waits while AppKit's loop has nothing else to do.
TICK = 0.25

# The most seconds macOS is kept waiting, once it has asked the app to end (a log out, a
# restart, a shut down), for the satellite to stop. Past it macOS is told to go ahead all the
# same: an app which never answers has macOS give the log out or shut down up, saying an app
# stopped it. In all but something gone wrong the satellite stops within a second or two.
STOP_WAIT = 10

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
            # Looked at again under the lock, so work which finished just as the wait ended
            # is taken rather than thrown away, and work not yet started can't then start.
            finished = done.is_set()
            if not finished:
                state["given_up"] = True
        if not finished:
            raise TimeoutError(f"the main thread didn't finish the work within {wait} seconds")
    if "error" in state:
        raise state["error"]
    return state["result"]


def later(work: Callable[[], None], failed: str) -> None:
    """
    Has the main thread do work once it can, and returns at once, without waiting for it.

    Args:
        work: What to do.
        failed: What's logged if work raises: an exception mustn't escape into AppKit.
    """
    _post(lambda: _call_safely(work, failed))


class _AppKitLoop:
    """
    AppKit's loop on the main thread: an app with no Dock icon and no menu bar of its own (the
    accessory policy), a timer calling tick, and a delegate passing on a reopen.
    """

    def __init__(self, terminate_code: int = 0):
        """
        Args:
            terminate_code: What the process exits with once macOS has ended the app - see
                _will_terminate.
        """
        self._app = None
        self._terminate_code = terminate_code
        # Set once macOS has asked the app to end (logging out, a Quit from the system), and
        # is waiting to be told it may; and whether it has been told, which is only ever done
        # once, though tick goes on calling stop until AppKit ends the process.
        self._terminating = False
        self._replied = False
        # When it asked, by time.monotonic, from which STOP_WAIT runs.
        self._asked_at = 0.0

    @property
    def terminating(self) -> bool:
        """Whether macOS itself has asked the app to end (a log out, a shut down, a Quit from the system)."""
        return self._terminating

    @property
    def waited_out(self) -> bool:
        """Whether macOS has been waiting STOP_WAIT seconds or more for its answer, and still hasn't had it."""
        return self._terminating and not self._replied and time.monotonic() - self._asked_at >= STOP_WAIT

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
        delegate.calls = (tick, reopen, self._should_terminate, self._will_terminate)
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

    def _should_terminate(self) -> None:
        """
        macOS has asked the app to end, and has been told to wait (NSTerminateLater). It's
        taken the way launchd's stop is, so the satellite stops cleanly first, and stop() then
        tells macOS it may go ahead - as it also does STOP_WAIT seconds from now, if the
        satellite hasn't stopped by then (see run's tick).
        """
        self._terminating = True
        self._asked_at = time.monotonic()
        os.kill(os.getpid(), signal.SIGTERM)

    def _will_terminate(self) -> None:
        """
        macOS is ending the app, the satellite having stopped and cleaned up. AppKit would
        exit 0 itself, which the launcher takes for a satellite to start again, so a log out,
        a restart or a Quit from Activity Monitor would start Nova again two seconds later:
        the process exits with terminate_code (the satellite's QUIT_CODE) instead, so the
        launcher ends too.
        """
        logger.info(f"macOS is ending Nova, so it exits with {self._terminate_code}")
        logging.shutdown()
        _exit(self._terminate_code)

    def stop(self) -> None:
        """
        Ends start()'s loop. Only called on the main thread, from tick.

        While macOS is waiting to end the app, it's told it may instead (never told no, which
        would cancel a log out): AppKit then ends the process, through _will_terminate, as the
        satellite has already stopped.
        """
        app = self._app
        if app is None:
            return
        if self._terminating:
            if not self._replied:
                self._replied = True
                app.replyToApplicationShouldTerminate_(True)
            return
        import AppKit

        app.stop_(None)
        # stop: takes effect only once the loop has handled an event, so one is posted.
        event = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            AppKit.NSEventTypeApplicationDefined, (0, 0), 0, 0, 0, None, 0, 0, 0)
        app.postEvent_atStart_(event, True)


_delegate_cls = None


def _delegate_class():
    """
    The app delegate's class, made once: an Objective-C class can't be defined twice in one
    process.
    """
    global _delegate_cls
    if _delegate_cls is not None:
        return _delegate_cls
    import AppKit
    import Foundation

    class NovaAppDelegate(Foundation.NSObject):
        def tick_(self, timer):
            _call_safely(self.calls[0], "Couldn't look at the satellite")

        def applicationShouldHandleReopen_hasVisibleWindows_(self, app, visible):
            _call_safely(self.calls[1], "Couldn't pass on Nova being opened again")
            return False

        def applicationShouldTerminate_(self, app):
            # Asked to end (logging out, a Quit from the system): the satellite is stopped
            # first, and the loop answers once it has - see _AppKitLoop.stop.
            _call_safely(self.calls[2], "Couldn't stop the satellite to end the app")
            return AppKit.NSTerminateLater

        def applicationWillTerminate_(self, notification):
            _call_safely(self.calls[3], "Couldn't end the app with the satellite's code")

    _delegate_cls = NovaAppDelegate
    return _delegate_cls


def _exit(code: int) -> None:
    """Ends the process at once with code, as AppKit's own exit would end it with 0."""
    os._exit(code)


def _call_safely(call: Callable[[], None], failed: str) -> None:
    """Calls call, logging anything it raises: an exception mustn't escape into AppKit."""
    try:
        call()
    except Exception:
        logger.exception(failed)


def run(make: Callable[[], Any], on_reopen: Callable[[Any], None] = lambda made: None,
        loop: Optional[Any] = None, terminate_code: int = 0,
        on_terminate: Callable[[Any], None] = lambda made: None) -> int:
    """
    Makes and runs the satellite on a thread of its own while the main thread runs AppKit's
    loop, until the satellite has finished. Called on the main thread.

    SIGINT and SIGTERM (Ctrl+C, launchd stopping the LaunchAgent, logging out, Activity
    Monitor's Quit, which sends the satellite SIGTERM alone) have the satellite stop as its
    Quit does, with terminate_code, so the launcher doesn't start it again - when the
    launcher passed the signal on it is ending anyway. The handlers from before are put
    back afterwards. When it is macOS which asked the app to end, it is answered once the
    satellite has stopped, or after STOP_WAIT seconds whether it has or not.

    Args:
        make: Makes the satellite, on its thread, as Satellite(Config()) does.
        on_reopen: Given the satellite when the app is opened again while it's running; not
            called before the satellite is made.
        loop: The main thread's loop (start(tick, reopen) and stop()); AppKit's when None.
        terminate_code: What the process exits with when macOS ends the app or a signal
            stops it (a log out, a restart, a Quit from Activity Monitor): the satellite's
            QUIT_CODE, so the launcher doesn't start it again.
        on_terminate: Given the satellite just before it is stopped, when macOS itself asked
            the app to end - never for a signal alone, which an update or a deploy sends too -
            so the satellite can take that stop for the user's Quit.

    Returns:
        What the process exits with: the code the satellite exited with (0 for none), or 1
        when it couldn't be made or ended in an error.
    """
    loop = loop if loop is not None else _AppKitLoop(terminate_code)
    lock = threading.Lock()
    state = {"made": None, "stopping": False, "code": 1}

    def stop_made(made):
        # Only AppKit's loop knows macOS asked the app to end: a loop without the word never did.
        if getattr(loop, "terminating", False):
            on_terminate(made)
        made.stop(terminate_code)

    def satellite():
        try:
            made = make()
            with lock:
                state["made"] = made
                stopping = state["stopping"]
            if stopping:
                stop_made(made)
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
            stop_made(made)

    def tick():
        if not thread.is_alive():
            loop.stop()
        elif getattr(loop, "waited_out", False):
            # Only AppKit's loop is ever asked by macOS. It ends the process once it has its
            # answer, with the satellite's thread as it is: nothing more is cleaned up.
            logger.warning(f"The satellite hadn't stopped {STOP_WAIT} seconds after macOS asked Nova to end, so "
                           f"macOS is told to go ahead without it")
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
        try:
            loop.start(tick, reopen)
        except Exception:
            # Without the main thread's loop there's no icon, menu or shortcut, so the
            # satellite is stopped rather than left running unseen.
            logger.exception("AppKit's loop couldn't run")
            with lock:
                state["stopping"] = True
                made = state["made"]
            if made is not None:
                made.stop(1)
            thread.join(MAIN_WAIT)
            return 1
        thread.join()
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
    return state["code"]
