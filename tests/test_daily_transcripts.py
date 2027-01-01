"""
Checks the plain text of each day's conversations (see transcripts.py): a file a day, a line for everything said,
only while "Keep what's said in the logs" is on, and none kept for ever.
"""

import os
import stat
import threading
from datetime import datetime

import pytest

from voice_assistant import transcripts
from voice_assistant.transcripts import keep_line

AT = datetime(2027, 1, 1, 15, 48, 12)


@pytest.fixture(autouse=True)
def afresh(monkeypatch):
    """As if nothing had been kept or had failed yet."""
    monkeypatch.setattr(transcripts, "_tidied", {})
    monkeypatch.setattr(transcripts, "_warned", False)


@pytest.fixture
def folder(tmp_path):
    return str(tmp_path / "conversations")


def read(folder, day="2027-01-01"):
    with open(os.path.join(folder, f"{day}.txt"), encoding="utf-8") as file:
        return file.read()


def test_each_line_says_when_where_who_and_what(folder):
    assert keep_line(folder, AT, "kitchen", "You: Is there a pitch free tonight?")
    assert keep_line(folder, AT.replace(second=14), "kitchen", "Nova: I'll look into it.")
    assert read(folder) == ("15:48:12  kitchen  You: Is there a pitch free tonight?\n"
                            "15:48:14  kitchen  Nova: I'll look into it.\n")


def test_a_day_has_a_file_of_its_own(folder):
    keep_line(folder, AT, "pc", "You: Good night.")
    keep_line(folder, datetime(2027, 1, 2, 0, 0, 1), "pc", "You: Good morning.")
    assert sorted(os.listdir(folder)) == ["2027-01-01.txt", "2027-01-02.txt"]
    assert read(folder, "2027-01-02") == "00:00:01  pc  You: Good morning.\n"


def test_what_runs_over_several_lines_is_kept_on_one(folder):
    keep_line(folder, AT, "pc", "\nNova: First.\n\nThen  £60.\u2028Done.")
    assert read(folder) == "15:48:12  pc  Nova: First. Then £60. Done.\n"


@pytest.mark.skipif(os.name != "posix", reason="Windows' modes say nothing of who may read")
def test_only_nova_may_read_them(folder):
    keep_line(folder, AT, "pc", "You: Hello.")
    assert stat.S_IMODE(os.stat(folder).st_mode) == 0o700
    assert stat.S_IMODE(os.stat(os.path.join(folder, "2027-01-01.txt")).st_mode) == 0o600


def test_nothing_is_written_while_what_is_said_is_not_kept(folder):
    assert not keep_line(folder, AT, "pc", None)
    assert not os.path.exists(folder)


@pytest.mark.parametrize("line", ["You: Hello.", None])
def test_a_file_goes_after_its_days_whether_or_not_more_is_kept(folder, line):
    # 90 days before 1 January is 3 October.
    for day in ("2026-10-02", "2026-10-03", "2026-12-31"):
        keep_line(folder, datetime.fromisoformat(day), "pc", "You: Hello.")
    keep_line(folder, AT, "pc", line)
    assert [name for name in sorted(os.listdir(folder)) if name < "2027"] == ["2026-10-03.txt", "2026-12-31.txt"]


def test_only_its_own_files_are_taken_away(folder):
    os.makedirs(folder)
    for name in ("notes.txt", "2026-01-01.txt.bak", "2026-13-45.txt"):
        open(os.path.join(folder, name), "w").close()
    keep_line(folder, AT, "pc", "You: Hello.")
    assert sorted(os.listdir(folder)) == ["2026-01-01.txt.bak", "2026-13-45.txt", "2027-01-01.txt", "notes.txt"]


def test_what_cannot_be_kept_is_logged_once_without_the_words_and_never_raised(tmp_path, caplog):
    blocked = tmp_path / "file"
    blocked.write_text("not a folder")
    for _ in range(2):
        assert not keep_line(str(blocked), AT, "pc", "You: my secret")
    assert len(caplog.records) == 1 and "my secret" not in caplog.text
    # Once it works again, the next failure is worth a line of its own.
    assert keep_line(str(tmp_path / "fine"), AT, "pc", "You: Hello.")
    assert not keep_line(str(blocked), AT, "pc", "You: my secret")
    assert len(caplog.records) == 2


def test_satellites_speaking_at_once_keep_their_lines_whole(folder):
    def talk(name):
        for number in range(50):
            keep_line(folder, AT, name, f"You: {number}")

    threads = [threading.Thread(target=talk, args=(name,)) for name in ("pc", "kitchen")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    lines = read(folder).splitlines()
    assert sorted(lines) == sorted(f"15:48:12  {name}  You: {number}" for name in ("pc", "kitchen") for number in range(50))
