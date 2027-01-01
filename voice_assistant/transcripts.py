"""
Transcripts Module
Keeps each day's conversations as plain text, to be read through: what was said to Nova and everything said back,
a helper's answer, a timer or a message included, each line with its time and the satellite it was at.

The log has most of the words too, but among everything else it logs, cut short, and only until it's started afresh.
A file a day goes in the logs' conversations folder - only while logging.log_transcripts is on - and each is taken
away KEPT_DAYS after its day, so what was said isn't kept for ever.
"""

import logging
import os
import re
import threading
from datetime import date, datetime, timedelta
from typing import Dict, Optional

# Logger setup
logger = logging.getLogger(__name__)

# How many days a day's conversations are kept after it.
KEPT_DAYS = 90

# What a day's file is called, so that nothing else put in the folder is ever taken away.
_DAYS_FILE = re.compile(r"(\d{4}-\d\d-\d\d)\.txt")

# Held while a line is written. Each satellite's session writes from a thread of its own.
_lock = threading.Lock()

# The day each folder last had its old files taken away on.
_tidied: Dict[str, date] = {}

# Whether a failure has been logged since a line was last written, so a disk which stays full is one line in the log
# and not one for everything said.
_warned = False


def keep_line(folder: str, at: datetime, satellite: str, line: Optional[str]) -> bool:
    """
    Adds a line to the day's conversations, and with a day's first takes away the files which are too old - which is
    done while nothing is kept as well, or switching that off would keep the last ones for good.

    Best-effort: a failure is only logged, and without the words, as this must never be what stops a reply.

    Args:
        folder: Where the files are. Made, readable by Nova's own user only, if it isn't there.
        at: When it was said, by the clock on the wall.
        satellite: The name of the satellite it was said at.
        line: Who said what, e.g. "You: What time is it?" - or None while what's said isn't to be kept.

    Returns:
        Whether a line was written.
    """
    global _warned
    try:
        with _lock:
            if _tidied.get(folder) != at.date():
                _tidied[folder] = at.date()
                _tidy(folder, at.date() - timedelta(days=KEPT_DAYS))
            if line is None:
                return False
            os.makedirs(folder, mode=0o700, exist_ok=True)
            path = os.path.join(folder, f"{at:%Y-%m-%d}.txt")
            # Its mode is only set as it's made.
            with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as file:
                file.write(f"{at:%H:%M:%S}  {satellite}  {' '.join(line.split())}\n")
        _warned = False
        return True
    except Exception as error:
        if not _warned:
            _warned = True
            logger.warning(f"Could not keep what was said in {folder}: {type(error).__name__}")
        return False


def _tidy(folder: str, oldest: date) -> None:
    """Takes away the days' files from before a day, leaving anything else in the folder alone."""
    if not os.path.isdir(folder):
        return
    for name in os.listdir(folder):
        found = _DAYS_FILE.fullmatch(name)
        try:
            if found and date.fromisoformat(found[1]) < oldest:
                os.remove(os.path.join(folder, name))
        except (ValueError, OSError) as error:
            logger.warning(f"Left {name} among the conversations kept: {type(error).__name__}")
