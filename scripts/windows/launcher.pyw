"""
Launcher.

Runs Nova's satellite on the Windows PC, and starts it again whenever it exits, except
when the user chose Quit in its tray menu (exit code 10), which ends the launcher too.
Restart in the menu (exit code 11) starts it again after the shortest wait, whatever came
before. The satellite is run through the venv's Nova.exe when that exists, so Windows names
the program Nova, and through pythonw.exe otherwise. Task Scheduler starts this at the
user's logon, with the venv's Nova.exe when install.ps1 built it (else pythonw.exe) so there's
no window, because its own restart on failure doesn't reliably restart a process which
exits. Where the satellite is installed is install.ps1's business: everything is under
%LOCALAPPDATA%\\nova (app, config and data), the user's own.

It is started in three ways:
  --logon  by the logon task. If the user turned "Start with Windows" off in the tray's
           menu, the satellite leaves the file no_logon_start in the data folder, and this
           ends at once, before it touches anything.
  --open   by the Start-menu shortcut "Nova". If a launcher is already running, this asks
           the running satellite to open its settings page and ends.
  nothing  by a deploy, which wants the satellite running whatever the user chose.
Anything else is ignored with a line in the log: a launcher which refuses to start is worse
than one which ignores a typo.

Windows never sends SIGTERM, so a logoff, a shutdown or a deploy ends the satellite
without its clean-up, leaving its running mark. A fresh launcher follows each of those,
so it takes the mark away before its first start, and the brain isn't told of an unclean
stop; a satellite which crashes while the launcher runs still leaves it for the next.

Only one launcher runs in the user's session: the Start-menu shortcut "Nova", which
names Nova's music in Windows' media controls (docs/decisions/0031), points here too,
and opening it would otherwise start a second satellite beside the first.

An update's helper (update_pc.ps1) dies with the PC if it is shut down while the helper is
replacing the code, and the code folder is then part old and part new. The helper leaves a
mark while it does that, so before its first start the launcher puts the helper's snapshot
back, as the helper's own take-back would have, and leaves the result for the old code to tell
the brain - see take_back_unfinished_update.

A satellite which can't start until something is put right shows its grey icon saying so,
and stays. Where no icon can be shown - it exits with code 78 for that, or fails fast three
times in a row, as with a broken install - the launcher says so itself, in one message box in
its whole run: the last line the satellite wrote, where its log is, and that it is tried again.
"""

import ctypes
import filecmp
import http.client
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from logging.handlers import RotatingFileHandler
from typing import Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("launcher")

# A run shorter than this is a failure, and the wait before the next one doubles.
FAST_SECONDS = 60
# The wait after a run which lasted, and the start of the climb after one which didn't.
FIRST_WAIT = 2
# The longest wait, so a satellite which can't start (a broken install, say) is tried
# again every five minutes at most.
LONGEST_WAIT = 300
# The satellite's stderr log is moved aside when it reaches this size, so it and its one
# earlier copy hold about twice as much at most, however long the satellite runs.
STDERR_LOG_MOST = 1_000_000

# What the satellite exits with when Quit or Restart is chosen in its tray menu: the
# satellite's own QUIT_CODE and RESTART_CODE, copied here because the launcher imports nothing
# of Nova's (a test holds the two to each other).
QUIT_CODE = 10
RESTART_CODE = 11
# What the satellite exits with when it can't start until something is put right and its icon
# couldn't be shown to say so: the satellite's own NOT_STARTED_EXIT_STATUS, copied here as the
# two above are. The user is then told at once, and otherwise after this many fast failures
# in a row.
NOT_STARTED_CODE = 78
TOLD_AFTER = 3
# What the user is told first, as the box's first line or the Mac's alert's heading.
CANT_START = "Nova can't start"
# The most of the satellite's last line which is shown: one of its log's lines can be long.
LINE_MOST = 300
# What the satellite's log puts before each line's words, which its copy on stderr has too:
# the date and time, the module and the level (logging_setup.py's format).
LOG_PREFIX = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+ - \S+ - [A-Z]+ - ")
# The file the satellite leaves in its data folder while "Start with Windows" is off, which
# the logon start looks for (the satellite's NO_LOGON_MARK is this name in the data folder).
NO_LOGON_MARK = "no_logon_start"
# How long to wait for the running satellite to answer a request to open its page.
OPEN_TIMEOUT = 2

# The mutex the running launcher holds, named for the user's session alone, which a second
# launcher finds already there.
MUTEX_NAME = "Local\\NovaSatelliteLauncher"
# What GetLastError says when CreateMutexW opened one which was already there.
ERROR_ALREADY_EXISTS = 183

# The mutex's handle, kept for as long as the launcher runs - Windows lets it go as the
# process ends, and the next launcher can run.
_mutex = None

# In the update folder, what an update's helper (update_pc.ps1) leaves for the launcher: the
# mark which says the code is being replaced and its snapshot is whole, {version, previous},
# and the file the helper holds open, shared with nobody, for as long as it runs.
BEGAN_MARK = "began.json"
HELPER_LOCK = "helper.lock"
# The files in the venv which a snapshot keeps even when it keeps no more of the venv - the
# helper's own $venvFiles, each as the parts of its path (a test holds the two together).
VENV_FILES = (("Scripts", "Nova.exe"), ("requirements-pc.sha256",), ("nova-exe.sha256",))
# What the brain is told of an update which was stopped part way and taken back: the Pi's own
# words for the same thing (scripts/update_satellite.sh).
STOPPED_PART_WAY = "The update was stopped part way, so it was taken back."
# And of one which couldn't be: the helper's own words, with what the user has to do.
COULDNT_TAKE_BACK = "The new code couldn't be taken back."
INSTALL_AGAIN = {"why": "The new code couldn't be taken back, so run Nova's installer again on that PC, from the "
                        "folder Nova's code was unpacked into.",
                 "command": "powershell -ExecutionPolicy Bypass -File scripts\\windows\\setup.ps1"}
# A commit's id, as the COMMIT file and an update's version hold it.
COMMIT_ID = re.compile(r"[0-9a-f]{40}")


class Backoff:
    """How long to wait before starting the satellite again."""

    def __init__(self):
        self.wait = FIRST_WAIT
        # How many runs in a row have been failures, by the same measure.
        self.failures = 0

    def next_wait(self, ran_for: float) -> float:
        """
        Args:
            ran_for: How long the satellite ran, in seconds.

        Returns:
            Seconds to wait before starting it again: 2 after a run of a minute or
            more, and after a shorter one the wait doubles each time, to 300.
        """
        if ran_for >= FAST_SECONDS:
            self.wait = FIRST_WAIT
            self.failures = 0
            return self.wait
        self.failures += 1
        wait = self.wait
        self.wait = min(self.wait * 2, LONGEST_WAIT)
        return wait

    def reset(self) -> None:
        """Goes back to the shortest wait, as after a run which lasted."""
        self.wait = FIRST_WAIT
        self.failures = 0


def open_stderr_log(path: str, most: int = STDERR_LOG_MOST) -> logging.Logger:
    """
    Args:
        path: The satellite's stderr log.
        most: The size in bytes at which it is moved to `<path>.1`, replacing that.

    Returns:
        A logger of its own which writes bare lines to the file, and not to the launcher's.
    """
    log = logging.getLogger("satellite-stderr")
    for old in list(log.handlers):
        log.removeHandler(old)
        old.close()
    handler = RotatingFileHandler(path, maxBytes=most, backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False
    return log


class LastLine(logging.Handler):
    """
    Keeps the last line the satellite wrote to stderr which wasn't blank, as the stderr log
    is given it: the error itself after a traceback, or the one line a satellite which can't
    start says why in.
    """

    def __init__(self):
        super().__init__()
        self.line: Optional[str] = None

    def emit(self, record: logging.LogRecord) -> None:
        line = record.getMessage()
        if line.strip():
            self.line = line


def cant_start_words(line: Optional[str], code: Optional[int], log: str) -> str:
    """
    What the user is told under CANT_START, when no icon of Nova's can say it.

    Args:
        line: The last line the satellite wrote, or what the launcher has to say of a
            satellite it couldn't start; None if there was nothing.
        code: What the satellite exited with, said when there's no line.
        log: The log which has the rest.

    Returns:
        The line, without the date, module and level its log put before it; where the log
        is; and that Nova is tried again.
    """
    if line:
        said = LOG_PREFIX.sub("", line).strip()[:LINE_MOST]
    else:
        said = f"It stopped with exit code {code}, and said nothing."
    return f"{said}\n\nIts log is {log}\n\nNova tries again by itself, within five minutes."


def worth_telling(code: Optional[int], failures: int) -> bool:
    """
    Args:
        code: What the satellite exited with.
        failures: How many runs in a row have failed fast, this one included.

    Returns:
        Whether the user is told, if they haven't been in this launcher's run: at once when
        the satellite couldn't show its own icon to say why it can't start, else on the
        third fast failure in a row.
    """
    return code == NOT_STARTED_CODE or failures >= TOLD_AFTER


def telling(show: Callable[[str], None], words: str) -> threading.Thread:
    """
    Args:
        show: Shows the user the words and waits for their OK: box here, the Mac's alert there.
        words: What to show.

    Returns:
        A thread, not yet started, which shows them - so the launcher's loop never waits for
        an OK, and a failure to show them is only a line in its log.
    """
    def run():
        try:
            show(words)
        except Exception as error:
            logger.warning(f"Couldn't tell the user Nova can't start: {error!r}")

    return threading.Thread(target=run, daemon=True, name="told")


def box(words: str) -> None:
    """
    Shows the words in a Windows message box named Nova, and waits for OK - nothing off
    Windows, where the tests run. It is kept above other windows, as the launcher has no
    window for it to belong to and it could open behind them, but it isn't brought to the
    front: that could take a key meant for whatever is being typed in.

    Args:
        words: What it says.
    """
    if sys.platform != "win32":
        return
    message_box = ctypes.windll.user32.MessageBoxW
    message_box.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint)
    # MB_OK, MB_ICONWARNING and MB_TOPMOST.
    message_box(None, words, "Nova", 0x00000000 | 0x00000030 | 0x00040000)


def copy_lines(stream, log: logging.Logger) -> None:
    """
    Writes each line the satellite puts on its stderr to a log, until it closes it. Reading
    to the end also keeps the pipe from filling and holding the satellite up.

    Args:
        stream: The satellite's stderr, opened in binary.
        log: Where each line goes.
    """
    try:
        for line in iter(stream.readline, b""):
            log.info(line.decode("utf-8", errors="replace").rstrip("\r\n"))
    except OSError as error:
        logger.warning(f"Couldn't read the satellite's stderr: {error}")


class _Kernel32:
    """The two calls of Windows' kernel32 the launcher makes, with the last error read as ctypes keeps it."""

    def __init__(self):
        self._dll = ctypes.WinDLL("kernel32", use_last_error=True)
        self._dll.CreateMutexW.restype = ctypes.c_void_p
        self._dll.CreateMutexW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p)

    def CreateMutexW(self, security, owned, name):
        return self._dll.CreateMutexW(security, owned, name)

    def GetLastError(self):
        return ctypes.get_last_error()


def _kernel32():
    """Windows' kernel32 - None off Windows, where the tests run."""
    if sys.platform != "win32":
        return None
    return _Kernel32()


def only_launcher() -> bool:
    """
    Takes the launchers' mutex, unless another launcher has it.

    Returns:
        False if another launcher is already running - True otherwise, including off
        Windows, and when the mutex can't be made, as two launchers are better than none.
    """
    global _mutex
    kernel32 = _kernel32()
    if kernel32 is None:
        return True
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if not handle:
        logger.warning(f"Couldn't make the launchers' mutex (error {kernel32.GetLastError()}), so carrying on")
        return True
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        return False
    _mutex = handle
    return True


def program(app: str) -> str:
    """
    Args:
        app: The folder the satellite is installed in.

    Returns:
        The venv's Nova.exe if it's there, else its pythonw.exe.
    """
    scripts = os.path.join(app, "venv", "Scripts")
    nova = os.path.join(scripts, "Nova.exe")
    if os.path.exists(nova):
        return nova
    return os.path.join(scripts, "pythonw.exe")


def ask_to_open(data: str) -> bool:
    """
    Asks the running satellite to open its settings page, at the port it wrote in its
    running mark. Never raises: whatever goes wrong is a line in the log.

    Args:
        data: The data folder, where the running mark is.

    Returns:
        True if the satellite was asked and said yes, False if it couldn't be.
    """
    try:
        with open(os.path.join(data, "running"), encoding="utf-8") as file:
            port = json.load(file)["press_port"]
        # A bool is an int to Python, and True isn't a port.
        if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
            raise ValueError(f"{port!r} isn't a port")
        request = urllib.request.Request(f"http://127.0.0.1:{port}/open", data=b"", method="POST",
                                         headers={"X-Nova-Press": "1", "Host": f"127.0.0.1:{port}"})
        # An opener of its own with no proxies, so the system's settings can't send this
        # local request anywhere else.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=OPEN_TIMEOUT):
            pass
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError) as error:
        # OSError holds the missing mark, a refused connection, a timeout and an HTTP error;
        # HTTPException a stranger on the port which doesn't speak HTTP;
        # ValueError the mark which isn't JSON; KeyError and TypeError one of another shape.
        logger.warning(f"Couldn't ask the running Nova to open its page: {error!r}")
        return False
    logger.info("Asked the running Nova to open its page")
    return True


def helper_running(update: str) -> bool:
    """
    Whether an update's helper is still running. It holds HELPER_LOCK open, shared with
    nobody, from its start to its end, so Windows refuses anyone else the file meanwhile, and
    lets it go the moment the helper ends, however it ends.

    Args:
        update: The update folder.

    Returns:
        False if the file can be opened, or isn't there; True if it can't be, whatever the
        reason - a helper taken for running is left alone, which is always safe.
    """
    try:
        with open(os.path.join(update, HELPER_LOCK), "r+b"):
            return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _same(one: str, other: str) -> bool:
    """
    Whether two files are the same by their size and their time, as robocopy judges it. The
    time to the last digit: the helper's snapshot keeps each file's own, and whatever an
    update has written since has a newer one, even a file of the same size with other words.
    """
    try:
        first, second = os.stat(one), os.stat(other)
    except OSError:
        return False
    return first.st_size == second.st_size and first.st_mtime_ns == second.st_mtime_ns


def _copy_over(source: str, target: str) -> None:
    """
    Copies a file over another, with its time. Where Windows won't have the other written - it
    is the program this launcher is itself running from - it is moved aside first, which
    Windows does allow, and left there as <name>.old.
    """
    try:
        shutil.copy2(source, target)
    except PermissionError:
        os.replace(target, target + ".old")
        shutil.copy2(source, target)


def _mirror(source: str, target: str, leave: Tuple[str, ...] = ()) -> None:
    """
    Makes one folder hold exactly what another holds, as the helper's robocopy /MIR does: a
    file which is already the same by size and time is not touched, any other is copied over,
    and what the source doesn't have is removed.

    Args:
        source: The folder to copy from. If it isn't there nothing is changed.
        target: The folder to make the same; made if it isn't there.
        leave: Names directly in either folder which are left out, as the venv is.

    Raises:
        OSError: Something couldn't be read, written or removed.
    """
    entries = list(os.scandir(source))
    os.makedirs(target, exist_ok=True)
    wanted = set()
    for entry in entries:
        if entry.name in leave:
            continue
        wanted.add(entry.name)
        there = os.path.join(target, entry.name)
        if entry.is_dir(follow_symlinks=False):
            if os.path.isfile(there) or os.path.islink(there):
                os.remove(there)
            _mirror(entry.path, there)
        else:
            if os.path.isdir(there) and not os.path.islink(there):
                shutil.rmtree(there)
            if not _same(entry.path, there):
                _copy_over(entry.path, there)
    for entry in list(os.scandir(target)):
        if entry.name in leave or entry.name in wanted:
            continue
        if entry.is_dir(follow_symlinks=False):
            shutil.rmtree(entry.path)
        else:
            os.remove(entry.path)


def _put_back(app: str, snapshot: str) -> None:
    """
    Puts an update's snapshot back over the code, as the helper's Restore-Snapshot does: the
    code without the venv, the whole venv if the helper kept it (it does when the packages
    were about to change), and the venv's three files it always keeps.

    Raises:
        OSError: It couldn't all be put back.
    """
    _mirror(os.path.join(snapshot, "app"), app, leave=("venv",))
    venv = os.path.join(app, "venv")
    whole = os.path.join(snapshot, "venv")
    if os.path.isdir(whole):
        _mirror(whole, venv)
    for parts in VENV_FILES:
        kept = os.path.join(snapshot, "venv-files", parts[-1])
        there = os.path.join(venv, *parts)
        if not os.path.exists(kept):
            continue
        # Judged by what they hold, not by size and time: the two marks are the same size
        # whatever they say. And one which holds the same is never written, as Nova.exe, if
        # the update didn't build it again, is the program this launcher is running from.
        if os.path.exists(there) and filecmp.cmp(kept, there, shallow=False):
            continue
        os.makedirs(os.path.dirname(there), exist_ok=True)
        _copy_over(kept, there)


def _write_whole(path: str, text: str) -> None:
    """Writes a file through a temporary name moved into place, so it is never read half written."""
    with open(path + ".tmp", "w", encoding="utf-8") as file:
        file.write(text)
    os.replace(path + ".tmp", path)


def take_back_unfinished_update(base: str, running: Callable[[str], bool] = helper_running) -> Optional[bool]:
    """
    Puts the code back as it was before an update whose helper never finished: the PC was shut
    down or restarted under it, so nothing took the half-installed code back, and the launcher
    would otherwise start whatever mix of old and new is there.

    The helper's mark says the code was being replaced and its snapshot is whole. If the
    helper is still running it is left to it: it starts this launcher itself and then waits
    to see the new code reconnect. If the new code already said it had, the update ended well
    and only the mark is taken away. Otherwise the snapshot is put back, the COMMIT file says
    the version from before, and the failure is left where the helper leaves one - result.json
    for the old code to tell the brain as it starts, failed.json so the version isn't offered
    again unasked. One try: the mark goes whether or not it worked, and where it didn't, the
    result says to run the installer again.

    Args:
        base: The install's folder, %LOCALAPPDATA%\\nova.
        running: Says whether the helper is still running, given the update folder.

    Returns:
        None if there was nothing to take back; True if the snapshot was put back; False if it
        couldn't be.
    """
    update = os.path.join(base, "data", "update")
    mark = os.path.join(update, BEGAN_MARK)
    try:
        # A PowerShell which wrote it may have put a byte-order mark first.
        with open(mark, encoding="utf-8-sig") as file:
            began = json.load(file)
        version, previous = began["version"], began.get("previous")
        if not isinstance(version, str) or not COMMIT_ID.fullmatch(version):
            raise ValueError("no version")
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError) as error:
        logger.warning(f"Couldn't read the mark an update's helper left ({error!r}), so it is taken away")
        _forget(mark)
        return None
    if running(update):
        logger.info("An update's helper is still running, so the code is left to it")
        return None
    try:
        with open(os.path.join(update, "confirmed"), encoding="utf-8-sig") as file:
            confirmed = file.read().strip()
    except OSError:
        confirmed = ""
    if confirmed == version:
        logger.info("The last update ended well, though its helper never finished: nothing to take back")
        _forget(mark)
        return None
    logger.warning(f"An update to {version[:7]} was stopped part way, so the code from before it is put back")
    result: Dict = {"version": version, "ok": False, "error": STOPPED_PART_WAY}
    taken = True
    try:
        app = os.path.join(base, "app")
        _put_back(app, os.path.join(update, "previous"))
        if isinstance(previous, str) and COMMIT_ID.fullmatch(previous):
            _write_whole(os.path.join(app, "COMMIT"), previous + "\n")
    except OSError as error:
        logger.error(f"Couldn't put the code back: {error!r}")
        result = {"version": version, "ok": False, "error": COULDNT_TAKE_BACK, "needs_you": [INSTALL_AGAIN]}
        taken = False
    try:
        for name in ("failed.json", "result.json"):
            _write_whole(os.path.join(update, name), json.dumps(result))
    except OSError as error:
        logger.error(f"Couldn't leave the update's result for the brain: {error!r}")
    _forget(mark)
    return taken


def _forget(path: str) -> None:
    """Removes a file, which may already be gone; a failure is only a line in the log."""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError as error:
        logger.warning(f"Couldn't remove {path}: {error}")


def main(argv: Optional[List[str]] = None):
    """
    Args:
        argv: The arguments after the program's name, as sys.argv[1:] has them if None.
    """
    if argv is None:
        argv = sys.argv[1:]
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        sys.exit("LOCALAPPDATA isn't set, so there's nowhere to look for Nova")
    base = os.path.join(local, "nova")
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

    # Before anything else, the running satellite's mark above all, is touched - so this is
    # first, and takes neither the mutex nor the mark.
    if "--logon" in argv and os.path.exists(os.path.join(data, NO_LOGON_MARK)):
        logger.info('"Start with Windows" is off, so the launcher exits without starting the satellite')
        return
    if not only_launcher():
        logger.info("Another launcher is already running, so this one exits")
        if "--open" in argv:
            ask_to_open(data)
        return

    # Before the satellite is first started, and never in the way of starting it.
    try:
        take_back_unfinished_update(base)
    except Exception as error:
        logger.error(f"Couldn't look for an update which was stopped part way: {error!r}")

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
    # The satellite's RUNNING_MARK, left by the last logon's satellite or the one a deploy
    # ended, neither of which was a crash - see above.
    try:
        os.remove(os.path.join(data, "running"))
    except FileNotFoundError:
        pass
    except OSError as error:
        logger.warning(f"Couldn't take away the last run's mark: {error}")
    while True:
        started = time.monotonic()
        # What the user is told with, if this run is one to tell them of.
        said.line, where = None, stderr_path
        try:
            # pythonw has no console to write to, so the satellite's own log is the record -
            # and what it writes to stderr, a failure before that log is set up included, is
            # copied to a log of its own. That holds a copy of the satellite's log too, so it
            # is kept to about 2 MB, however long the satellite runs.
            with subprocess.Popen(command, cwd=app, env=environment, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                  creationflags=subprocess.CREATE_NO_WINDOW) as satellite:
                copy_lines(satellite.stderr, stderr_log)
                code = satellite.wait()
        except OSError as error:
            logger.error(f"Couldn't start the satellite: {error}")
            code = None
            said.line, where = f"Couldn't start the satellite: {error}", handler.baseFilename
        ran_for = time.monotonic() - started
        if code == QUIT_CODE:
            logger.info("The satellite was quit, so the launcher ends")
            return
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
                logger.info("Telling the user Nova can't start, in a box")
                telling(box, f"{CANT_START}.\n\n{cant_start_words(said.line, code, where)}").start()
        logger.warning(f"The satellite exited (code {code}) after {ran_for:.0f} s; starting it again in {wait:.0f} s")
        time.sleep(wait)


if __name__ == "__main__":
    main()
