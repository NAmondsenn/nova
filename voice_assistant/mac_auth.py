"""
Mac Auth Module.

The Mac satellite's way to give the user's OK to a big action, as windows_hello.py is the
PC's (docs/decisions/0037): the brain sends an approval, and this asks Touch ID with the
action's description as the prompt's reason - macOS shows it as "Nova is trying to approve
this: ...". Only a verified finger is a yes, and only his own Cancel is a no: anything else
- a finger not recognised too often, the fallback, a lockout, macOS cancelling it, a prompt
withdrawn - is no answer at all, so the brain goes on waiting for the phone.

Only biometrics are asked for (the policy with biometrics alone, with no fallback button),
never the login password, so the Mac approves only where a finger is there to be read: Touch
ID not enrolled, or the lid shut on a desk with no Touch ID keyboard, and it says it doesn't.
The Keychain is never read.

It goes through LocalAuthentication by PyObjC, which is only on the Mac: imported on first
use, and only on darwin, so the Pi and the brain never need it. Without it, or off a Mac,
TouchID isn't available and the satellite's hello says it doesn't approve.

LocalAuthentication needs no particular thread and answers on a queue of its own, so the
prompts are asked from a thread of TouchID's own, one at a time; the main thread is used only
to bring Nova to the front first, and never waited on for long.
"""

import collections
import logging
import sys
import threading
import time
from typing import Any, Callable, Dict, Optional

from voice_assistant import mac_main

logger = logging.getLogger(__name__)

# The most of a description shown as the prompt's reason.
MESSAGE_MOST = 200

# The prompt's reason; macOS puts "Nova is trying to" before it.
REASON = "approve this: {}"

# LAError's code for his own Cancel - the only answer which refuses.
USER_CANCEL = -2

# LAPolicyDeviceOwnerAuthenticationWithBiometrics: Touch ID alone, never the password.
POLICY_BIOMETRICS = 1

# How often, in seconds, the owning thread looks whether the prompt showing should be
# withdrawn.
POLL = 0.1

# How long an invalidated prompt has to answer before the owning thread stops waiting on
# it - so a prompt macOS won't end can't hold up every one after it for ever.
CANCEL_WAIT = 10

# The most seconds the main thread is waited for to bring Nova to the front before a
# prompt; past it, the prompt is asked all the same.
ACTIVATE_WAIT = 1

# The most seconds close waits for the owning thread to go.
CLOSE_WAIT = 5

# How many withdrawn ids are remembered, so an approval which arrives after its withdraw
# is never shown.
WITHDRAWN_KEPT = 50


class _LocalAuthentication:
    """
    The parts of LocalAuthentication TouchID uses, imported when this is made - which raises
    ImportError where PyObjC's LocalAuthentication isn't installed. Tests give TouchID a
    fake of this instead, with the same methods.
    """

    def __init__(self):
        import LocalAuthentication

        self._la = LocalAuthentication

    def can_use(self) -> bool:
        """Whether Touch ID can be asked: there's a sensor to hand, and a finger enrolled."""
        context = self._la.LAContext.alloc().init()
        usable, _error = context.canEvaluatePolicy_error_(POLICY_BIOMETRICS, None)
        return bool(usable)

    def evaluate(self, reason: str, reply: Callable[[bool, Optional[int]], None]) -> Any:
        """
        Shows a Touch ID prompt and returns at once.

        Args:
            reason: Shown on the prompt, after "Nova is trying to".
            reply: Called once, on LocalAuthentication's own queue, with whether he was
                verified and the LAError's code if not.

        Returns:
            The prompt's context, which invalidate takes.
        """
        context = self._la.LAContext.alloc().init()
        # No "Enter Password" button: only a finger approves.
        context.setLocalizedFallbackTitle_("")
        self._activate()

        def handler(success, error):
            reply(bool(success), int(error.code()) if error is not None else None)

        context.evaluatePolicy_localizedReason_reply_(POLICY_BIOMETRICS, reason, handler)
        return context

    @staticmethod
    def _activate():
        """
        Brings Nova to the front, so the prompt shows over whatever he's using. Best effort:
        a busy main thread or a failure is logged, and the prompt is asked all the same.
        """
        def activate():
            import AppKit

            AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)

        try:
            mac_main.on_main(activate, ACTIVATE_WAIT)
        except Exception as e:
            logger.info(f"Nova couldn't come to the front for Touch ID's prompt ({type(e).__name__})")

    @staticmethod
    def invalidate(handle: Any) -> None:
        """Takes a prompt away; its reply then comes with the code for the app cancelling it."""
        handle.invalidate()


def _short(id: str) -> str:
    """Enough of an approval's id ("approval-" and the request's) to tell it apart in the log."""
    return id.removeprefix("approval-")[:8]


def _load_backend():
    """LocalAuthentication's parts, on a Mac with PyObjC's LocalAuthentication installed - else None, said in the log."""
    if sys.platform != "darwin":
        return None
    try:
        return _LocalAuthentication()
    except ImportError as e:
        logger.info(f"PyObjC's LocalAuthentication isn't installed, so this satellite can't approve ({e})")
    except Exception as e:
        logger.warning(f"LocalAuthentication couldn't be loaded, so this satellite can't approve ({type(e).__name__})")
    return None


class _Ask:
    """One approval asked: its reason, and how it ended."""

    def __init__(self, id: str, reason: str):
        self.id = id
        self.reason = reason
        # True verified, False his own Cancel, None no answer.
        self.answer: Optional[bool] = None
        self.cancelled = False
        self.done = threading.Event()


class TouchID:
    """
    Asks Touch ID for the user's OK, one prompt at a time, for as long as the satellite
    runs. Has the same interface as WindowsHello, and never raises into its callers: a
    prompt which fails is no answer, logged.
    """

    def __init__(self, backend: Optional[Any] = None):
        """
        Args:
            backend: LocalAuthentication's parts, as _LocalAuthentication has them - left
                out, they're loaded, on a Mac with PyObjC's LocalAuthentication installed.
                Tests give a fake.
        """
        self._backend = backend if backend is not None else _load_backend()
        # Guards the asks and the withdrawn ids, used from the link's thread, the
        # approvals' own and the owning one.
        self._lock = threading.Lock()
        self._asks: Dict[str, _Ask] = {}
        self._withdrawn: "collections.deque[str]" = collections.deque(maxlen=WITHDRAWN_KEPT)
        self._closing = False
        # The kind of failure last logged, so one which keeps happening is logged once
        # until a prompt works again.
        self._failing: Optional[str] = None
        self._waiting: "collections.deque[_Ask]" = collections.deque()
        self._wake = threading.Condition(self._lock)
        self._owner: Optional[threading.Thread] = None
        self._available = False
        if self._backend is None:
            return
        try:
            self._available = bool(self._backend.can_use())
        except Exception as e:
            logger.info(f"Touch ID's availability couldn't be seen, so this satellite can't approve "
                        f"({type(e).__name__})")
            return
        if not self._available:
            logger.info("Touch ID isn't available (none enrolled, or no sensor to hand), so this satellite can't "
                        "approve")
            return
        # One thread of its own, never the main one, so one prompt shows at a time and
        # nothing the satellite does waits on a prompt.
        self._owner = threading.Thread(target=self._serve, daemon=True, name="touch-id")
        self._owner.start()

    @property
    def available(self) -> bool:
        """Whether Touch ID can be asked - and so whether the hello says the satellite approves."""
        return self._available

    def ask(self, id: str, description: str) -> Optional[bool]:
        """
        Asks Touch ID for the user's OK, and waits for the answer - in turn after any
        prompts before it.

        Args:
            id: The approval's id, as the brain sent it.
            description: What would be done, shown in the prompt's reason, cut to
                MESSAGE_MOST characters.

        Returns:
            True only if his finger was verified; False only if he pressed Cancel; None,
            no answer to send, for anything else: any other error, a failure, one
            withdrawn or asked already, and when Touch ID isn't available.
        """
        if not self._available:
            return None
        with self._lock:
            if self._closing or id in self._withdrawn or id in self._asks:
                return None
            ask = _Ask(id, REASON.format(description[:MESSAGE_MOST]))
            self._asks[id] = ask
            self._waiting.append(ask)
            self._wake.notify_all()
        ask.done.wait()
        return ask.answer

    def withdrawn(self, id: str) -> bool:
        """Whether the brain withdrew this approval - so its answer, if any, is no longer wanted."""
        with self._lock:
            return id in self._withdrawn

    def cancel(self, id: str) -> None:
        """
        Withdraws an approval: one still waiting its turn ends now with no answer and never
        shows; the one showing is invalidated, which takes its prompt away; and one not yet
        asked is remembered, so it never shows. Never waits for macOS.
        """
        with self._lock:
            self._withdrawn.append(id)
            ask = self._asks.get(id)
            if ask is None:
                return
            ask.cancelled = True
            # It has no answer now: the brain has stopped waiting for it. The owning
            # thread invalidates its prompt if it's showing, or skips it at its turn.
            ask.done.set()
            self._wake.notify_all()

    def _serve(self):
        """The owning thread: shows each prompt in turn, until closed."""
        while True:
            with self._lock:
                while not self._waiting and not self._closing:
                    self._wake.wait()
                if self._closing:
                    return
                ask = self._waiting.popleft()
            self._show(ask)

    def _show(self, ask: _Ask):
        """Shows one prompt and waits for its answer, invalidating it if withdrawn - on the owning thread."""
        try:
            if ask.done.is_set():
                return
            replied = threading.Event()
            reply: Dict[str, Any] = {}

            def answered(success: bool, code: Optional[int]):
                reply["success"], reply["code"] = success, code
                replied.set()

            handle = self._backend.evaluate(ask.reason, answered)
            cancelled_at = None
            while not replied.wait(POLL):
                with self._lock:
                    cancel = ask.cancelled or self._closing
                if cancel and cancelled_at is None:
                    cancelled_at = time.monotonic()
                    try:
                        self._backend.invalidate(handle)
                    except Exception as e:
                        logger.info(f"Touch ID's prompt couldn't be withdrawn ({type(e).__name__})")
                if cancelled_at is not None and time.monotonic() - cancelled_at > CANCEL_WAIT:
                    # Given up on, so the next prompt isn't held behind it.
                    logger.warning("Touch ID's prompt didn't go when withdrawn, so it's left")
                    return
            success, code = reply["success"], reply["code"]
            answer = True if success else (False if code == USER_CANCEL else None)
            logger.info(f"Touch ID's answer to approval {_short(ask.id)}: "
                        f"{'verified' if success else f'error {code}'}")
            with self._lock:
                if not ask.done.is_set():
                    ask.answer = answer
            self._failing = None
        except Exception as e:
            kind = type(e).__name__
            if self._failing != kind:
                logger.warning(f"Touch ID couldn't ask for approval, so it's not answered ({kind})")
            self._failing = kind
        finally:
            with self._lock:
                self._asks.pop(ask.id, None)
            ask.done.set()

    def close(self) -> None:
        """Ends every approval waiting with no answer, withdraws the one showing, and lets the owning thread go."""
        with self._lock:
            self._closing = True
            asks = list(self._asks.values())
            self._waiting.clear()
            self._wake.notify_all()
        for ask in asks:
            ask.done.set()
        owner = self._owner
        if owner is None or owner is threading.current_thread():
            return
        owner.join(CLOSE_WAIT)
        if owner.is_alive():
            logger.warning("Touch ID took too long to close")
