"""
Launcher.

Runs Nova's satellite on the Mac, and starts it again whenever it exits, except when the
user chose Quit in its menu-bar menu (exit code 10), which ends the launcher with exit code
0, so launchd's KeepAlive {SuccessfulExit: false} leaves it ended. Restart in the menu (exit
code 11) starts it again after the shortest wait, whatever came before. It is the PC's
launcher (scripts/windows/launcher.pyw) for the Mac, and takes that one's backoff, stderr log
and request to open the page from it, by its path. The satellite is run through Nova.app's
own executable, so macOS names it Nova and asks for the microphone for Nova, and through
the venv's python3 if Nova.app isn't there. Everything is under ~/Library/Application
Support/Nova (app, config and data), as install.sh lays it out.

It is started in three ways, each through Nova.app's executable:
  --logon  by the logon LaunchAgent, named after Nova.app's bundle id, at login. If the
           user turned "Start at login" off in the menu, the satellite leaves the file
           no_logon_start in the data folder, and this ends at once, with 0, before it
           touches anything.
  --open   by opening Nova.app, which runs this with --open when given no arguments. If a
           launcher is already running, this asks the running satellite to open its
           settings page and ends.
  nothing  by the LaunchAgent of that name with .start added, which a deploy starts,
           wanting the satellite running whatever the user chose.
Anything else is ignored with a line in the log: a launcher which refuses to start is worse
than one which ignores a typo.

macOS sends SIGTERM at logout, and a deploy and an update send it too. The launcher passes
it to the satellite, which cleans up as it does for Ctrl+C - its running mark taken away -
waits up to 10 s for that, ends it if it hasn't, and exits with 0. So unlike the PC's, this
launcher leaves the running mark alone at its start: a mark it finds was left by a satellite
which really didn't stop cleanly. A mute of the microphone Nova started is left as it is by
such a stop - the input volume at 0, with its hour and the level from before kept in the data
folder for the next satellite to carry on - and is ended, the level put back, only when the
user quits: the menu's Quit, or macOS itself asking the app to end, as a log out does.

Only one launcher runs at a time, by a lock on data/launcher.lock: opening Nova.app while
Nova runs would otherwise start a second satellite beside the first.

A satellite which can't start until something is put right shows its grey icon saying so,
and stays. Where no icon can be shown - it exits with code 78 for that, or fails fast three
times in a row, as with a broken install - the launcher says so itself, in one alert in its
whole run, as the PC's does in a message box.
"""

import ctypes
import fcntl
import importlib.machinery
import importlib.util
import logging
import os
import signal
import subprocess
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from typing import List, Optional


def _load_pc_launcher():
    """Imports the PC's launcher.pyw by its path, which Python doesn't know the ending of."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "windows", "launcher.pyw")
    loader = importlib.machinery.SourceFileLoader("nova_pc_launcher", path)
    spec = importlib.util.spec_from_loader("nova_pc_launcher", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


_pc = _load_pc_launcher()
Backoff = _pc.Backoff
open_stderr_log = _pc.open_stderr_log
copy_lines = _pc.copy_lines
ask_to_open = _pc.ask_to_open
LastLine = _pc.LastLine
cant_start_words = _pc.cant_start_words
worth_telling = _pc.worth_telling
telling = _pc.telling
FIRST_WAIT = _pc.FIRST_WAIT
CANT_START = _pc.CANT_START

# The PC's launcher logs to this too, so ask_to_open's lines land in this launcher's log.
logger = logging.getLogger("launcher")

# What the satellite exits with when Quit or Restart is chosen in its menu: the satellite's
# own QUIT_CODE and RESTART_CODE, copied here because the launcher imports nothing of Nova's
# (a test holds the two to each other).
QUIT_CODE = 10
RESTART_CODE = 11
# The file the satellite leaves in its data folder while "Start at login" is off.
NO_LOGON_MARK = "no_logon_start"
# The file in the data folder whose lock the running launcher holds.
LOCK_NAME = "launcher.lock"
# How long the satellite is given for its clean-up after SIGTERM before it is ended.
STOP_WAIT = 10
# How long to wait, once the satellite has ended, for the last of its stderr: something it
# started may hold the pipe open after it, and that mustn't hold the launcher up.
COPY_WAIT = 2

# CoreFoundation, which every Mac has, and two of its numbers: the encoding of the text
# handed to it, UTF-8 (kCFStringEncodingUTF8), and the alert's kind, a caution
# (kCFUserNotificationCautionAlertLevel).
CORE_FOUNDATION = "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
UTF8 = 0x08000100
CAUTION = 2

# The lock file, open for as long as the launcher runs - macOS lets the lock go as the
# process ends, and the next launcher can run.
_lock = None


def folders():
    """
    Returns:
        Nova's folder in the user's Application Support, and Nova.app's executable.
    """
    home = os.path.expanduser("~")
    return (os.path.join(home, "Library", "Application Support", "Nova"),
            os.path.join(home, "Applications", "Nova.app", "Contents", "MacOS", "Nova"))


def program(app: str) -> str:
    """
    Args:
        app: The folder the satellite is installed in.

    Returns:
        Nova.app's executable if it's there, else the venv's python3.
    """
    nova = folders()[1]
    if os.access(nova, os.X_OK):
        return nova
    return os.path.join(app, "venv", "bin", "python3")


def only_launcher(data: str) -> bool:
    """
    Takes the launchers' lock, unless another launcher has it.

    Args:
        data: The data folder, where the lock file is.

    Returns:
        False if another launcher is already running - True otherwise, including when the
        lock can't be taken for another reason, as two launchers are better than none.
    """
    global _lock
    try:
        file = open(os.path.join(data, LOCK_NAME), "a")
    except OSError as error:
        logger.warning(f"Couldn't open the launchers' lock ({error}), so carrying on")
        return True
    try:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        file.close()
        return False
    except OSError as error:
        file.close()
        logger.warning(f"Couldn't take the launchers' lock ({error}), so carrying on")
        return True
    _lock = file
    return True


def alert(words: str) -> None:
    """
    Raises a macOS alert headed CANT_START over the words, and waits for OK - nothing off a
    Mac, where the tests run. It is CoreFoundation's own (CFUserNotificationDisplayAlert),
    called through ctypes: it needs none of Nova's packages, so it is there when a missing
    one is why Nova can't start, nor the main thread, nor any permission, as a notification
    would; and macOS shows it as Nova's, not a script's.

    Args:
        words: What it says under its heading.

    Raises:
        OSError: When macOS wouldn't show it.
    """
    if sys.platform != "darwin":
        return
    library = ctypes.CDLL(CORE_FOUNDATION)
    library.CFStringCreateWithCString.restype = ctypes.c_void_p
    library.CFStringCreateWithCString.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32)
    library.CFRelease.argtypes = (ctypes.c_void_p,)
    # The time limit, the kind, three addresses (an icon, a sound, translations), the heading,
    # the words, three buttons' names, and where the answer goes.
    library.CFUserNotificationDisplayAlert.restype = ctypes.c_int32
    library.CFUserNotificationDisplayAlert.argtypes = (
        (ctypes.c_double, ctypes.c_ulong) + (ctypes.c_void_p,) * 8 + (ctypes.POINTER(ctypes.c_ulong),))
    heading = library.CFStringCreateWithCString(None, CANT_START.encode("utf-8"), UTF8)
    message = library.CFStringCreateWithCString(None, words.encode("utf-8"), UTF8)
    answer = ctypes.c_ulong()
    try:
        # No time limit, and nothing named but the heading and the words: macOS's own icon
        # for a caution and the one button, OK.
        failed = library.CFUserNotificationDisplayAlert(0, CAUTION, None, None, None, heading, message,
                                                        None, None, None, ctypes.byref(answer))
    finally:
        for text in (heading, message):
            if text:
                library.CFRelease(text)
    if failed:
        raise OSError(f"macOS wouldn't show the alert (error {failed})")


def _start_without_sigterm(thread: threading.Thread) -> None:
    """
    Starts a helper thread with SIGTERM blocked in it from its first instruction, so SIGTERM
    is always taken by the main thread: one taken by a helper would leave the main thread
    waiting on the satellite, which then never hears of it. A thread takes the mask of the
    thread which starts it, so it is blocked here for the start and unblocked after.

    Args:
        thread: The thread, not yet started.
    """
    blocked = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
    try:
        thread.start()
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, blocked)


class _Stopping(Exception):
    """Raised by SIGTERM's handler to end the wait between two runs."""


class _Stop:
    """SIGTERM's handler: passes it to the satellite, gives it STOP_WAIT, and has the launcher end."""

    def __init__(self):
        self.asked = False
        self.satellite: Optional[subprocess.Popen] = None
        self.sleeping = False
        self._timer: Optional[threading.Timer] = None

    def __call__(self, signum, frame):
        if not self.asked:
            self.asked = True
            logger.info("Asked to stop, so the satellite is stopped and the launcher ends")
            self.end_satellite()
        if self.sleeping:
            raise _Stopping

    def end_satellite(self) -> None:
        """Sends the running satellite SIGTERM, and SIGKILL if it's still there STOP_WAIT later."""
        satellite = self.satellite
        if satellite is None or self._timer is not None:
            return
        try:
            satellite.send_signal(signal.SIGTERM)
        except OSError:
            return

        def kill():
            logger.warning(f"The satellite didn't stop within {STOP_WAIT} s, so it is ended")
            try:
                satellite.kill()
            except OSError:
                pass

        self._timer = threading.Timer(STOP_WAIT, kill)
        self._timer.daemon = True
        _start_without_sigterm(self._timer)

    def ended(self) -> None:
        """The satellite has ended: its SIGKILL, if one is waiting, is called off."""
        self.satellite = None
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None


def _run_satellite(command: List[str], app: str, environment: dict, stderr_log: logging.Logger,
                   stop: _Stop) -> Optional[int]:
    """
    Runs the satellite once, to its end.

    Returns:
        Its exit code, or None if it couldn't be started.
    """
    try:
        satellite = subprocess.Popen(command, cwd=app, env=environment, stdin=subprocess.DEVNULL,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except OSError as error:
        logger.error(f"Couldn't start the satellite: {error}")
        return None
    stop.satellite = satellite
    # SIGTERM which came while it was being started.
    if stop.asked:
        stop.end_satellite()
    # What it writes to stderr, a failure before its own log is set up included, is copied
    # to a log of its own, on a thread, so the main thread is free to wait and take SIGTERM.
    copier = threading.Thread(target=copy_lines, args=(satellite.stderr, stderr_log), daemon=True, name="stderr")
    _start_without_sigterm(copier)
    code = satellite.wait()
    stop.ended()
    copier.join(COPY_WAIT)
    if not copier.is_alive():
        satellite.stderr.close()
    return code


def main(argv: Optional[List[str]] = None) -> int:
    """
    Args:
        argv: The arguments after the program's name, as sys.argv[1:] has them if None.

    Returns:
        What the launcher exits with: 0 whenever it ends by itself.
    """
    if argv is None:
        argv = sys.argv[1:]
    # First, so SIGTERM from the very start (a deploy, or a logout as Nova starts) ends the
    # launcher with 0 rather than as a failure, which launchd would start again.
    stop = _Stop()
    previous = signal.signal(signal.SIGTERM, stop)
    try:
        return _launch(argv, stop)
    except _Stopping:
        logger.info("The launcher was stopped, so it ends")
        return 0
    finally:
        signal.signal(signal.SIGTERM, previous)


def _launch(argv: List[str], stop: _Stop) -> int:
    """
    The launcher's work, once SIGTERM's handler is in place.

    Args:
        argv: The arguments after the program's name.
        stop: SIGTERM's handler.

    Returns:
        What the launcher exits with: 0 whenever it ends by itself.
    """
    base, _ = folders()
    app = os.path.join(base, "app")
    data = os.path.join(base, "data")
    logs = os.path.join(data, "logs")
    os.makedirs(logs, exist_ok=True)

    handler = RotatingFileHandler(os.path.join(logs, "launcher.log"), maxBytes=1_000_000, backupCount=2,
                                  encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

    unknown = [argument for argument in argv if argument not in ("--logon", "--open")]
    if unknown:
        logger.info(f"Ignoring the arguments {unknown!r}")

    # Before anything else is touched, the lock and the running satellite's mark above all.
    if "--logon" in argv and os.path.exists(os.path.join(data, NO_LOGON_MARK)):
        logger.info('"Start at login" is off, so the launcher exits without starting the satellite')
        return 0
    if not only_launcher(data):
        logger.info("Another launcher is already running, so this one exits")
        if "--open" in argv:
            ask_to_open(data)
        return 0

    # paths.py reads these two to find the install's settings, keys and saved data.
    environment = dict(os.environ, NOVA_CONFIG=os.path.join(base, "config"), NOVA_DATA=data)
    command = [program(app), os.path.join(app, "satellite.py")]
    stderr_path = os.path.join(logs, "satellite-stderr.log")
    stderr_log = open_stderr_log(stderr_path)
    said = LastLine()
    stderr_log.addHandler(said)
    backoff = Backoff()
    told = False
    logger.info("Launcher started")
    while not stop.asked:
        started = time.monotonic()
        # What the user is told with, if this run is one to tell them of.
        said.line, where = None, stderr_path
        code = _run_satellite(command, app, environment, stderr_log, stop)
        if stop.asked:
            break
        if code is None:
            # Why is in the launcher's own log.
            said.line, where = "The satellite couldn't be started.", handler.baseFilename
        ran_for = time.monotonic() - started
        if code == QUIT_CODE:
            logger.info("The satellite was quit, so the launcher ends")
            return 0
        if code == RESTART_CODE:
            # Chosen on purpose, so not a failure whatever came before: the shortest wait,
            # and the next failure starts its climb from the bottom.
            backoff.reset()
            wait = FIRST_WAIT
        else:
            wait = backoff.next_wait(ran_for)
            if not told and worth_telling(code, backoff.failures):
                # Once in the launcher's run, however long it goes on failing.
                told = True
                logger.info("Telling the user Nova can't start, in an alert")
                _start_without_sigterm(telling(alert, cant_start_words(said.line, code, where)))
        logger.warning(f"The satellite exited (code {code}) after {ran_for:.0f} s; starting it again in {wait:.0f} s")
        # Marked before the last look, so SIGTERM either is seen here or ends the wait.
        stop.sleeping = True
        try:
            if stop.asked:
                break
            time.sleep(wait)
        finally:
            stop.sleeping = False
    logger.info("The launcher was stopped, so it ends")
    return 0


if __name__ == "__main__":
    sys.exit(main())
