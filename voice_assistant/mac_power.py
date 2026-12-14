"""
Mac Power Module.

The Mac's power words - sleep, lock, screen off, shut down and restart - done by the Mac
itself, as nothing in Home Assistant reaches it the way HASS.Agent reaches the PC. See
docs/superpowers/specs/2026-11-26-mac-app-design.md and docs/decisions/0037 (shutting down
and restarting don't ask for an approval; the chime confirms each).

Sleep and screen off are pmset's, which needs no permission. Shut down and restart are
asked of System Events through osascript, so open documents are offered to be saved as
the Apple menu's do - which needs Nova to be allowed Automation of System Events. Locking
is login.framework's SACLockScreenImmediate, loaded by ctypes, with the display put to sleep
instead if it can't be. Every call to the Mac goes through the run and lock given to act,
which the tests replace, so this imports and is tested on any system.

Here too is how the pane of System Settings is opened where he allows Nova something macOS
has refused it (open_pane), as the menu's line saying so does.
"""

import ctypes
import logging
import re
import subprocess
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

# The most seconds each command is waited for: each returns at once, and a shut down
# carries on after osascript has.
COMMAND_WAIT = 10

# The most seconds the look at whether System Events may be told is waited for - short, as it's
# made before the brain answers, and under the brain's own wait for that answer (COMPUTER_WAIT,
# 5), so the reason is what he hears. While macOS's own prompt for the permission is up, the
# look runs out, and so it does when System Events is only slow to start: he is told the Mac
# didn't answer, and to allow it if macOS is asking, which is not a permission refused.
CHECK_WAIT = 3

# macOS's own number for an Apple event it didn't allow (-1743) or would have to ask about
# (-1744), as osascript ends what it says of a refusal - kept for the log, so refusals can be
# counted apart from anything else which made osascript fail.
REFUSAL_NUMBER = re.compile(rb"\((-174[34])\)")

# A harmless question which System Events itself has to answer, so it fails just as a shut down
# would without Automation. Not "get name": AppleScript answers an app's name, version, id and
# whether it's running itself, without an Apple Event, so the permission would never be checked.
CHECK_SCRIPT = 'tell application "System Events" to count processes'

# The power words which go through System Events, so need Nova allowed Automation of it.
NEEDS_AUTOMATION = ("off", "restart")

# Where SACLockScreenImmediate is - a private framework, as macOS has no public call to lock.
LOGIN_FRAMEWORK = "/System/Library/PrivateFrameworks/login.framework/Versions/Current/login"

# The panes of System Settings where Nova is allowed what it needs, as the addresses macOS
# opens them by: Privacy and Security, Microphone; and General, Login Items, whose "Allow in the
# Background" lists Nova's LaunchAgents.
PANES = {
    "microphone": "x-apple.systempreferences:com.apple.preference.security?Privacy_Microphone",
    "login_items": "x-apple.systempreferences:com.apple.LoginItems-Settings.extension",
}

# Each power word but lock, as the command which does it.
COMMANDS = {
    "sleep": ["pmset", "sleepnow"],
    "screen_off": ["pmset", "displaysleepnow"],
    "off": ["osascript", "-e", 'tell application "System Events" to shut down'],
    "restart": ["osascript", "-e", 'tell application "System Events" to restart'],
}


def _lock_screen() -> None:
    """
    Locks the screen at once, as Ctrl+Cmd+Q does.

    Raises:
        OSError: login.framework or its call isn't there, or the call said it failed.
    """
    try:
        login = ctypes.CDLL(LOGIN_FRAMEWORK)
        lock = login.SACLockScreenImmediate
    except AttributeError as e:
        raise OSError("SACLockScreenImmediate isn't in login.framework") from e
    lock.restype = ctypes.c_int
    failed = lock()
    if failed:
        raise OSError(f"SACLockScreenImmediate failed ({failed})")


def may_control(run: Callable[..., Any] = subprocess.run) -> Optional[bool]:
    """
    Whether Nova may tell System Events what to do - so a shut down or restart it refuses is
    said, before the chime, rather than silently not done.

    Args:
        run: Runs a command, as subprocess.run does - replaced by the tests.

    Returns:
        True if System Events answered a harmless question within CHECK_WAIT seconds; False if
        osascript came back having failed, which is macOS refusing Nova the Automation of it
        (or osascript not being there); and None if there was no answer in that time - macOS's
        own prompt for the permission being up, or System Events slow to start - which says
        nothing of whether Nova may.
    """
    try:
        run(["osascript", "-e", CHECK_SCRIPT], check=True, timeout=CHECK_WAIT, capture_output=True)
    except subprocess.TimeoutExpired:
        logger.info(f"System Events didn't answer within {CHECK_WAIT} seconds whether Nova may tell it what to do")
        return None
    except (OSError, subprocess.SubprocessError) as e:
        # Only macOS's number for the refusal: the rest of what osascript says is localised, and its own.
        said = getattr(e, "stderr", None)
        number = REFUSAL_NUMBER.search(said) if isinstance(said, bytes) else None
        logger.warning(f"Nova may not tell System Events what to do ({type(e).__name__}"
                       f"{', ' + number.group(1).decode() if number else ''})")
        return False
    return True


def open_pane(pane: str, run: Callable[..., Any] = subprocess.run) -> None:
    """
    Opens System Settings at the pane where Nova is allowed something.

    Args:
        pane: One of PANES.
        run: Runs a command, as subprocess.run does - replaced by the tests.

    Raises:
        KeyError: pane isn't one of them.
        subprocess.CalledProcessError: macOS couldn't open it.
        subprocess.TimeoutExpired: It took longer than COMMAND_WAIT seconds.
        OSError: The open command isn't there.
    """
    run(["open", PANES[pane]], check=True, timeout=COMMAND_WAIT, capture_output=True)


def act(kind: str, run: Callable[..., Any] = subprocess.run, lock: Optional[Callable[[], None]] = None) -> None:
    """
    Does one of the Mac's power words.

    Args:
        kind: One of protocol.POWER_KINDS.
        run: Runs a command, as subprocess.run does - replaced by the tests.
        lock: Locks the screen - _lock_screen unless given. If it raises OSError, the display
            is put to sleep instead, which locks it too when a password is asked on waking.

    Raises:
        ValueError: kind isn't one of them.
        subprocess.CalledProcessError: The command failed - for shut down or restart, most
            likely Nova not being allowed Automation of System Events.
        subprocess.TimeoutExpired: It took longer than COMMAND_WAIT seconds.
        OSError: The command isn't there.
    """
    if kind == "lock":
        try:
            (lock or _lock_screen)()
            return
        except OSError as e:
            logger.warning(f"Couldn't lock the Mac, so its display is put to sleep instead ({type(e).__name__})")
            command = COMMANDS["screen_off"]
    elif isinstance(kind, str) and kind in COMMANDS:
        command = COMMANDS[kind]
    else:
        raise ValueError("Not one of the Mac's power words")
    run(command, check=True, timeout=COMMAND_WAIT)
