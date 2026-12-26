"""
Logging Setup Module.

Where the assistant's logs go, and whether what's said is kept in them.

Everything used to go to one file which was never trimmed, so it grew without limit
on the SD card, and every word said to the assistant - and every reply - was kept
in it for good, as well as in the system journal.
"""

import logging
import os
import re
import threading
import time
from logging.handlers import RotatingFileHandler
from typing import BinaryIO, Callable, Iterator, List, Optional

# Passed as `extra` on any log line holding what was said, or a reply, so those
# lines can be left out - see log_transcripts.
TRANSCRIPT = {"transcript": True}

# A log file is started afresh once it reaches this size, keeping this many old ones.
MAX_LOG_BYTES = 5_000_000
OLD_LOGS_KEPT = 3

# How each line of the log begins: when it was written, by the clock on the wall.
_WHEN = "%Y-%m-%d %H:%M:%S"
_STAMPED = re.compile(r"(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d{3} - ")
# How much of a log is read at a time for its last minutes, from its end, and the most in all.
_BLOCK = 16 * 1024
_MOST_READ = 256 * 1024


class _TranscriptFilter(logging.Filter):
    """Leaves out log lines marked TRANSCRIPT while transcripts are switched off."""

    def __init__(self):
        super().__init__()
        self.keep_transcripts = True

    def filter(self, record: logging.LogRecord) -> bool:
        return self.keep_transcripts or not getattr(record, "transcript", False)


_transcripts = _TranscriptFilter()


def _log_thread_error(args):
    """
    Logs an error which ended a thread, with its traceback - set as threading.excepthook.
    Python's own hook only prints it to stderr, so a thread which died - the clock's,
    say - never reached the log file, nor the settings page's list of problems.

    Args:
        args: What threading gives its excepthook: the error's type, value and
            traceback, and the thread.
    """
    # A thread ending itself with sys.exit() is quiet, as it is with Python's own hook.
    if issubclass(args.exc_type, SystemExit):
        return
    name = args.thread.name if args.thread is not None else "unknown"
    logging.getLogger(__name__).error(f"The {name} thread stopped with an error",
                                      exc_info=(args.exc_type, args.exc_value, args.exc_traceback))


def setup_logging(log_file: str) -> List[logging.Handler]:
    """
    Sends log lines to a file which is trimmed as it grows, and to the console - the
    system journal, when running as a service - and an error which ends any thread
    there too.

    Args:
        log_file: Path to the log file. Its folder is created if need be.

    Returns:
        The handlers added, so they can be taken off again.
    """
    os.makedirs(os.path.dirname(log_file), exist_ok=True)
    formatter = logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")
    handlers = [RotatingFileHandler(log_file, maxBytes=MAX_LOG_BYTES, backupCount=OLD_LOGS_KEPT),
                logging.StreamHandler()]

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(_transcripts)
        root.addHandler(handler)
    threading.excepthook = _log_thread_error
    return handlers


def log_transcripts(enabled: bool):
    """
    Whether what's said to the assistant, and its replies, are kept in the logs -
    logging.log_transcripts in config.yaml.

    Args:
        enabled: False to leave them out.
    """
    _transcripts.keep_transcripts = bool(enabled)


def transcripts_logged() -> bool:
    """Whether what's said is being kept in the logs - see log_transcripts."""
    return _transcripts.keep_transcripts


def last_minutes(path: str, minutes: int = 10, most: int = 8000, now: Callable[[], float] = time.time) -> str:
    """
    What the log had in its last minutes, for a job about Nova herself: as it's written, the newest whole lines which
    fit. An error's lines, which don't say when they were written, go with the line above them which does. A log
    which has just been started afresh goes on in the older one, and only as much of either is read as is needed.

    Args:
        path: The log file.
        minutes: How far back to go.
        most: The most characters to give. A line longer than this is passed over.
        now: The time in seconds since 1970.

    Returns:
        The lines, oldest first, or "" for none. Never raises: what can't be read is left out.
    """
    # The newest first, how long they are with the line breaks between them, and how many of the oldest are still to be
    # told whether they're of those minutes, by the line above them.
    kept, size, unplaced, full = [], -1, 0, False
    try:
        # Read back from how it would be written, so the clocks changing makes no difference between the two.
        oldest = _written_at(time.strftime(_WHEN, time.localtime(now()))) - minutes * 60
        for line in _log_newest_first(path):
            stamp = _STAMPED.match(line)
            at = _written_at(stamp[1]) if stamp else None
            if at is not None and at < oldest:
                break
            if not full and len(line) <= most:
                full = size + 1 + len(line) > most
                if not full:
                    kept.append(line)
                    size, unplaced = size + 1 + len(line), unplaced + 1
            if at is not None:
                unplaced = 0
                if full:
                    break
    except Exception as error:
        logging.getLogger(__name__).warning(f"The log's last minutes couldn't all be read: {type(error).__name__}")
    return "\n".join(reversed(kept[:len(kept) - unplaced]))


def _written_at(when: str) -> Optional[float]:
    """When a line was written, in seconds, or None for what's no day or time."""
    try:
        return time.mktime(time.strptime(when, _WHEN))
    except (ValueError, OverflowError):
        return None


def _log_newest_first(path: str) -> Iterator[str]:
    """The lines of a log and then of the older one it goes on from, newest first, up to _MOST_READ of them."""
    room, read = _MOST_READ, None
    for name in (path, path + ".1"):
        try:
            file = open(name, "rb")
        except FileNotFoundError:
            # Not written to yet, or just being started afresh.
            continue
        with file:
            found = os.fstat(file.fileno())
            if (found.st_dev, found.st_ino) == read:
                # Started afresh since the first was opened, which this then is.
                return
            read = found.st_dev, found.st_ino
            yield from _newest_first(file, room)
            room -= found.st_size
        if room <= 0:
            return


def _newest_first(file: BinaryIO, room: int) -> Iterator[str]:
    """
    A file's lines from its end, reading no more than `room` bytes. A line whose beginning wasn't read is left out,
    and what isn't text is shown as that.
    """
    at, rest, first = file.seek(0, os.SEEK_END), b"", True
    while at > 0 and room > 0:
        size = min(_BLOCK, at, room)
        at, room = at - size, room - size
        file.seek(at)
        # The first line of a block may begin in the one before it.
        rest, *lines = (file.read(size) + rest).split(b"\n")
        if first and lines and not lines[-1]:
            # Not a line, but the end of the last.
            lines.pop()
        first = False
        yield from (line.decode(errors="replace") for line in reversed(lines))
    if at == 0 and rest:
        yield rest.decode(errors="replace")
