"""
Tests of the decision records in docs/decisions: each opens the same way, so a reader can tell
at a glance whether it still holds, and none points at a record that isn't there.
"""

import re
from pathlib import Path

RECORDS = Path(__file__).resolve().parent.parent / "docs" / "decisions"
INDEX = RECORDS / "README.md"

MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
# A record as a header names it: a link whose words are its number.
LINK = r"\[00\d\d\]\(00\d\d-[a-z0-9-]+\.md\)"
STATUS = rf"In use|In use \(changed by {LINK}(?:, {LINK})*\)|Superseded by {LINK}"
# "18 November 2026 · Status: In use · Agreed with the user", then anything it builds on.
HEADER = re.compile(rf"\d{{1,2}} (?:{MONTHS}) \d{{4}} · Status: (?:{STATUS}) · \S.*")


def records():
    """Returns: every record's path by its number, as "0001"."""
    return {path.name[:4]: path for path in sorted(RECORDS.glob("[0-9]*.md"))}


def lines(path):
    """Returns: the lines of a record or of the index."""
    return path.read_text(encoding="utf-8").splitlines()


def test_every_record_is_titled_by_its_number_and_says_when_its_status_and_who_decided():
    wrong = []
    for number, path in records().items():
        top = lines(path)
        if not top[0].startswith(f"# {number}: "):
            wrong.append(f"{path.name}, title: {top[0][:80]}")
        if top[1] or not HEADER.fullmatch(top[2]):
            wrong.append(f"{path.name}, header: {top[2][:80]}")
    assert not wrong, "\n".join(wrong)


def test_every_record_a_record_names_is_there():
    there = records()
    missing = [f"{path.name}:{at}: {named}"
               for path in [*there.values(), INDEX] for at, line in enumerate(lines(path), 1)
               for named in re.findall(r"\b00\d\d\b", line) if named not in there]
    assert not missing, "\n".join(missing)


def test_the_index_lists_every_record_once_by_area_and_every_changed_one_as_changed():
    parts = dict(part.split("\n", 1) for part in INDEX.read_text(encoding="utf-8").split("\n## ")[1:])
    by_area = re.findall(r"\]\((00\d\d)-", parts["By area"])
    wrong = [f"{number}: listed {by_area.count(number)} times by area"
             for number in records() if by_area.count(number) != 1]
    changed = re.findall(r"^- \[(00\d\d)\]", parts["Superseded or changed"], re.MULTILINE)
    wrong += [f"{number}: its header and the index disagree on whether it was changed"
              for number, path in records().items()
              if ("Status: In use ·" not in lines(path)[2]) != (number in changed)]
    assert not wrong, "\n".join(wrong)
