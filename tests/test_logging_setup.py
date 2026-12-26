"""
Logging Setup Test
Checks the log file is trimmed as it grows, and that what's said can be kept out of
the logs entirely.
"""

import logging
import threading
from datetime import datetime
from logging.handlers import RotatingFileHandler

import pytest

from voice_assistant import logging_setup
from voice_assistant.logging_setup import TRANSCRIPT


@pytest.fixture
def logs(tmp_path, real_logging):
    """Sets logging up into a temporary folder, and takes it down again afterwards."""
    handlers = real_logging(str(tmp_path / "logs" / "assistant.log"))
    return handlers, tmp_path / "logs" / "assistant.log"


def test_the_log_file_is_trimmed_as_it_grows(logs):
    # It used to be a plain FileHandler, which grew without limit on the SD card.
    handlers, _ = logs
    rotating = [h for h in handlers if isinstance(h, RotatingFileHandler)]
    assert rotating and rotating[0].maxBytes == logging_setup.MAX_LOG_BYTES
    assert rotating[0].backupCount == logging_setup.OLD_LOGS_KEPT


def test_what_was_said_can_be_kept_out_of_the_logs(logs):
    handlers, path = logs
    log = logging.getLogger("voice_assistant.test")

    logging_setup.log_transcripts(False)
    log.info("Processing query: 'what time is it'", extra=TRANSCRIPT)
    log.info("Wake word detected")
    logging_setup.log_transcripts(True)
    log.info("Processing query: 'pause the music'", extra=TRANSCRIPT)
    for handler in handlers:
        handler.flush()

    written = path.read_text()
    assert "what time is it" not in written
    assert "Wake word detected" in written and "pause the music" in written


def test_an_error_which_ends_a_thread_reaches_the_log_file(logs):
    # It used to go only to stderr, so a thread which died - the clock's, with every
    # timer and alarm - never showed in the log, nor on the page's list of problems.
    handlers, path = logs

    def fail():
        raise RuntimeError("an entry with no due_at")

    thread = threading.Thread(target=fail, name="clock")
    thread.start()
    thread.join()
    for handler in handlers:
        handler.flush()

    written = path.read_text()
    assert "ERROR" in written and "clock" in written
    assert "RuntimeError: an entry with no due_at" in written and "Traceback" in written


# The last minutes of the log, for a job about Nova herself

NOW = datetime(2026, 11, 5, 12, 0, 0).timestamp()


def line(minutes_ago, words, seconds=0):
    """A line as the log has it, written so many minutes before NOW."""
    at = datetime.fromtimestamp(NOW - minutes_ago * 60 - seconds)
    return f"{at:%Y-%m-%d %H:%M:%S},123 - voice_assistant.brain - INFO - {words}"


def last(path, **more):
    return logging_setup.last_minutes(str(path), now=lambda: NOW, **more)


def test_the_last_minutes_are_the_lines_of_those_minutes_oldest_first(tmp_path):
    path = tmp_path / "backend.log"
    path.write_text("\n".join([line(30, "long ago"), line(11, "just before"), line(9, "one"), line(1, "two")]) + "\n")
    assert last(path) == line(9, "one") + "\n" + line(1, "two")
    assert last(path, minutes=5) == line(1, "two")
    assert last(path, minutes=60).count("\n") == 3


def test_an_error_goes_with_the_line_it_belongs_to(tmp_path):
    path = tmp_path / "backend.log"
    old, new = [line(20, "old trouble"), "Traceback:", "  old"], [line(2, "new trouble"), "Traceback:", "  new"]
    path.write_text("\n".join(old + new) + "\n")
    assert last(path) == "\n".join(new)
    # Of one from before those minutes nothing is given, though its last lines say nothing of when they were written.
    path.write_text("\n".join(old) + "\n")
    assert last(path) == ""
    path.write_text("\n".join([old[0]] + ["x" * 50] * 1000) + "\n")
    assert last(path) == ""


def test_the_newest_whole_lines_which_fit_are_kept(tmp_path):
    path = tmp_path / "backend.log"
    path.write_text("\n".join(line(5, f"number {count} " + "x" * 100) for count in range(500)) + "\n")
    given = last(path)
    assert 7800 < len(given) <= 8000
    lines = given.split("\n")
    assert all(one.startswith("2026-11-05 11:55:00") for one in lines) and "number 499 " in lines[-1]
    assert last(path, most=len(lines[-1])) == lines[-1]
    two = "\n".join(lines[-2:])
    assert last(path, most=len(two)) == two and last(path, most=len(two) - 1) == lines[-1]


def test_a_line_too_long_to_fit_is_passed_over_for_those_before_it(tmp_path):
    path = tmp_path / "backend.log"
    path.write_text("\n".join([line(5, "before"), line(4, "y" * 9000), line(3, "after")]) + "\n")
    assert last(path) == line(5, "before") + "\n" + line(3, "after")


def test_the_end_of_an_error_too_long_to_fit_whole_is_given_if_it_is_of_those_minutes(tmp_path):
    path = tmp_path / "backend.log"
    path.write_text("\n".join([line(3, "trouble")] + [f"  frame {count} " + "z" * 90 for count in range(200)]) + "\n")
    given = last(path)
    assert 7800 < len(given) <= 8000 and "  frame 199 " in given and "trouble" not in given


def test_a_log_just_rolled_over_goes_on_in_the_older_file(tmp_path):
    path, older = tmp_path / "backend.log", tmp_path / "backend.log.1"
    older.write_text("\n".join([line(30, "long ago"), line(6, "older")]) + "\n")
    path.write_text(line(1, "newer") + "\n")
    assert last(path) == line(6, "older") + "\n" + line(1, "newer")
    # An error cut in two by it is put together again, and one rolled over just now has nothing in it yet.
    older.write_text("\n".join([line(6, "trouble"), "  first"]) + "\n")
    path.write_text("  second\n" + line(1, "newer") + "\n")
    assert last(path) == "\n".join([line(6, "trouble"), "  first", "  second", line(1, "newer")])
    path.write_text("")
    assert last(path) == line(6, "trouble") + "\n  first"


def test_a_log_rolled_over_while_it_is_read_is_given_once(tmp_path, monkeypatch):
    path = tmp_path / "backend.log"
    path.write_text(line(2, "only once") + "\n")
    read = logging_setup._newest_first

    def rolled(file, room):
        yield from read(file, room)
        if path.exists():
            path.rename(tmp_path / "backend.log.1")

    monkeypatch.setattr(logging_setup, "_newest_first", rolled)
    assert last(path) == line(2, "only once")


def test_no_more_of_a_log_is_read_than_is_needed(tmp_path, monkeypatch):
    path = tmp_path / "backend.log"
    path.write_text("\n".join(line(500 - count / 100, "n" * 80) for count in range(40_000)) + "\n")
    with open(path, "a") as file:
        file.write(line(1, "now") + "\n")
    read, real = [], open

    def counting(*args, **more):
        file = real(*args, **more)
        reads = file.read
        # A BufferedReader's own read can't be replaced, so what stands in for it hands the rest on.
        return Counted(file, lambda size=-1: read.append(size) or reads(size))

    class Counted:
        def __init__(self, file, read):
            self.file, self.read = file, read

        def __enter__(self):
            return self

        def __exit__(self, *raised):
            self.file.close()

        def __getattr__(self, name):
            return getattr(self.file, name)

    monkeypatch.setattr(logging_setup, "open", counting, raising=False)
    assert last(path) == line(1, "now")
    assert 0 < sum(read) <= 64 * 1024 and min(read) > 0
    # Not a file of one endless line either, nor the older one after it.
    read.clear()
    path.write_text("n" * 3_000_000)
    assert last(path) == "" and sum(read) <= 512 * 1024


def test_a_log_which_is_missing_or_broken_gives_what_there_is_and_never_raises(tmp_path):
    path = tmp_path / "backend.log"
    assert last(path) == "" and last(tmp_path) == "" and last(tmp_path / "no" / "such.log") == ""
    path.write_bytes(line(9, "one").encode() + b"\n\xff\xfe\x00broken\n" + line(2, "café").encode() + b"\n"
                     + line(1, "tw").encode() + b"\xc3")
    given = last(path)
    assert given.startswith(line(9, "one") + "\n��") and given.endswith(line(1, "tw") + "�")
    assert "café" in given
    path.write_bytes(b"\x00" * 100_000)
    assert last(path) == ""
    # Days and times which are none.
    path.write_text("2026-13-45 99:99:99,000 - a - INFO - b\n" + line(1, "good") + "\n")
    assert last(path) == line(1, "good")


def test_her_own_log_is_read_as_it_is_written(logs):
    handlers, path = logs
    logging.getLogger("voice_assistant.test").warning("Something went wrong")
    for handler in handlers:
        handler.flush()
    given = logging_setup.last_minutes(str(path))
    assert given.endswith("voice_assistant.test - WARNING - Something went wrong") and "\n" not in given
